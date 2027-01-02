"""Two books that name each other by numbers the case does not list, where other payments prove both numbers. Synthetic numbers."""
import pytest

from app import analysis_snapshot, db, mirror_pairs
from test_folder_evidence import accepted
from test_mirror_cards import _book, _case, _holders, _state

P, B, C, D, Q = "6000000001", "7000000001", "8000000001", "8000000002", "8000000003"
# What P's rows write for B, B's rows for P, and P's rows for somebody else.
N, Y, X = "9100000000000000001", "920000000000000002", "93000000000000000003"
DAY = "2041-03-15 "
PAIR = {P: [(DAY + "10:00:05", "出", N, "500.00")], B: [(DAY + "10:00:05", "进", Y, "500.00")]}
# Beside it the money passes through P: in from nobody known, on to somebody else.
HOP = {P: [(DAY + "10:00:01", "出", X, "500.00"), (DAY + "10:00:01", "进", "", "500.00")]}
OF_N = [(C, "2041-03-01 09:00:00", "110.00"), (D, "2041-03-02 09:00:00", "120.00"), (C, "2041-03-03 09:00:00", "130.00")]
OF_Y = [(C, "2041-03-05 09:00:00", "210.00"), (D, "2041-03-06 09:00:00", "220.00"), (C, "2041-03-07 09:00:00", "230.00")]


def _members(*more, of_n=OF_N, of_y=OF_Y, pair=PAIR):
    moves = {P: [], B: [], C: [], D: []}
    for book, clock, amount in of_n:
        moves[book].append((clock, "出", N, amount))
        moves[B].append((clock, "进", book, amount))
    for book, clock, amount in of_y:
        moves[book].append((clock, "进", Y, amount))
        moves[P].append((clock, "出", book, amount))
    for extra in (pair, *more):
        for book, rows in extra.items():
            moves.setdefault(book, []).extend(rows)
    # Two banks: neither file nor serial is the other's.
    return [(f"syn/流水{book}.csv", _book(book, "", *((*row[:4], {"交易流水号": f"SYN{book}{number}", **(row[4] if len(row) > 4 else {})})
                                                       for number, row in enumerate(sorted(rows, key=lambda row: row[:4]))))[1])
            for book, rows in moves.items()]


def _at_once(client, make_case, *more, **given):
    """All books in one import: the order is the business of one test alone."""
    cid = make_case("SYN proved numbers")
    accepted(client, cid, _members(*more, **given), scope_bank=None)
    return cid


def _joined(cid):
    """The pairs of 500.00 folded into one transfer, and the rows of 500.00 that wait."""
    pairs = db.q_raw("""select f.payee_account wrote,e.account,e.basis from mirror_pairs m join flows f on f.case_id=m.case_id and f.id=m.flow_id
        left join mirror_card_ends e on e.case_id=m.case_id and e.flow_id=m.flow_id and e.role='payee'
        where m.case_id=? and m.flow_id<>m.peer_id and f.amount=500 and f.self_account=f.payer_account""", [cid])
    waiting = db.q_raw("""select distinct f.id,f.self_account from mirror_group_members m join mirror_groups g using (case_id,group_key) join flows f on f.case_id=m.case_id and f.id=m.flow_id
        where m.case_id=? and g.verdict is null and f.amount=500""", [cid])
    return pairs, sorted(row["self_account"] for row in waiting)


@pytest.mark.parametrize("order", [1, -1], ids=["payer-first", "receiver-first"])
@pytest.mark.parametrize("hop", [(), (HOP,)], ids=["alone", "beside-a-hop"])
def test_two_proved_numbers_make_one_transfer(client, make_case, order, hop):
    cid = _case(client, make_case, *_members(*hop)[::order])
    [pair], waiting = _joined(cid)
    assert pair["account"] == B and pair["wrote"] == N and "两个号码各由别的往来证明" in pair["basis"] and waiting == []
    counted = db.q_raw("""select f.payee_account peer from flows f where f.case_id=? and f.amount=500 and f.self_account=? and f.self_account=f.payer_account
        and f.id not in (select flow_id from mirror_pairs where case_id=?) order by 1""", [cid, P, cid])
    assert [row["peer"] for row in counted] == ([X] if hop else [])
    # Six proving payments, the pair, and the hop's two rows.
    assert _state(client, cid)[1] == 7 + 2 * len(hop)


Q_ROWS = [(DAY + "10:00:06", "进", Y, "500.00")]
OPEN = {
    # Another payment to the number, another receipt from the other.
    "second-payment": [{P: [(DAY + "10:00:40", "出", N, "500.00")]}], "second-receipt": [{B: [(DAY + "10:00:40", "进", Y, "500.00")]}],
    # It names the book itself, or nobody.
    "names-the-book": [{P: [(DAY + "10:00:40", "出", B, "500.00")]}], "names-nobody": [{P: [(DAY + "10:00:40", "出", "", "500.00")]}],
    "masked": [{P: [(DAY + "10:00:40", "出", "9100****0001", "500.00")]}],
    # A third book receives from the same number.
    "a-third-book": [{Q: Q_ROWS}],
    # A third book's row of the same minute names nobody.
    "a-third-book-names-nobody": [{Q: [(DAY + "10:00:30", "进", "", "500.00")]}],
    "two-and-two": [{P: [(DAY + "10:00:40", "出", N, "500.00")], B: [(DAY + "10:00:41", "进", Y, "500.00")]}],
}


@pytest.mark.parametrize("form", OPEN)
def test_what_else_may_be_meant_is_asked(client, make_case, form):
    pairs, waiting = _joined(_at_once(client, make_case, *OPEN[form]))
    assert pairs == [] and {P, B} <= set(waiting)


@pytest.mark.parametrize("less", [{"of_n": OF_N[:2]}, {"of_y": OF_Y[:2]}, {"of_n": [(C, clock, amount) for _, clock, amount in OF_N]}], ids=["n-two-days", "y-two-days", "n-one-book"])
def test_one_proved_number_is_asked(client, make_case, less):
    pairs, waiting = _joined(_at_once(client, make_case, HOP, **less))
    # The payment to somebody else is no candidate beside one to the number proved; beside one to an unproved number it is.
    assert pairs == [] and waiting == ([P, B] if "of_y" in less else [P, P, B])


def test_a_number_that_meets_a_second_book_joins_no_pair(client, make_case):
    """The third book's receipt fits another payment to the number."""
    more = {P: [("2041-03-18 10:00:00", "出", N, "640.00")], Q: [("2041-03-18 10:00:01", "进", Y, "640.00")]}
    pairs, waiting = _joined(_at_once(client, make_case, more))
    assert pairs == [] and waiting == [P, B]


def test_a_row_that_serves_a_proof_is_no_such_pair(client, make_case):
    """B has a receipt that names P outright for the same payment."""
    pairs, waiting = _joined(_at_once(client, make_case, {B: [(DAY + "10:00:20", "进", P, "500.00")]}))
    assert pairs == [] and waiting.count(B) == 2


def test_the_pair_falls_with_its_proof(client, make_case):
    """Withdrawing a book the proof rests on leaves both rows counted and asked."""
    cid = _case(client, make_case, *_members())
    assert len(_joined(cid)[0]) == 1
    [source] = db.q_raw("""select distinct s.source_id,b.batch_id from flow_sources s join flows f on f.case_id=s.case_id and f.id=s.flow_id
        join evidence_sources b on b.case_id=s.case_id and b.source_id=s.source_id where s.case_id=? and f.self_account=?""", [cid, D])
    client.delete(f"/api/v1/cases/{cid}/sources/{source['source_id']}/operation", params={"expected_batch_id": str(source["batch_id"])}).raise_for_status()
    analysis_snapshot.invalidate(cid, refresh_source_index=False)
    client.get(f"/api/v1/cases/{cid}/stats").raise_for_status()
    assert _joined(cid) == ([], [P, B])


def test_another_number_beside_the_holders_name_is_asked(client, make_case):
    """The other payment writes a number nobody knows, but the name of the book's holder."""
    cid = make_case("SYN the holder's name")
    hop = {P: [(DAY + "10:00:01", "出", X, "500.00", {"对手户名": "合成乙"})]}
    accepted(client, cid, [*_members(hop), _holders((B, "", "合成乙"))], scope_bank=None)
    assert _joined(cid)[0] == [] and {P, B} == set(_joined(cid)[1])


def test_one_number_for_both_books_joins_nothing(client, make_case):
    """The same number on both rows is a third's, through whom both were paid."""
    pair = {P: [(DAY + "10:00:05", "出", N, "500.00")], B: [(DAY + "10:00:05", "进", N, "500.00")]}
    assert _joined(_at_once(client, make_case, pair=pair))[0] == []


def test_an_answer_that_tells_such_rows_apart_bars_both_numbers(client, make_case):
    later = {P: [("2041-03-18 10:00:00", "出", N, "640.00")], B: [("2041-03-18 10:00:01", "进", Y, "640.00")]}
    cid = _at_once(client, make_case, later)
    ids = [row["id"] for row in db.q_raw("select id from flows where case_id=? and amount=640 order by id", [cid])]
    [rule] = mirror_pairs.rule_groups(cid, ids)
    mirror_pairs.decide(cid, rule["group_key"], ids, "separate", analysis_snapshot.revision(cid))
    pairs, waiting = _joined(cid)
    assert pairs == [] and waiting == [P, B]
