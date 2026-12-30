"""A list does not give a card to one account where another prints it, and explains it no longer once the user told its match apart (v86).
Synthetic data only."""
import pytest

from app import analysis_snapshot, db, mirror_doubts, mirror_pairs
from test_folder_evidence import accepted
from test_mirror_cards import A as TWO, B as ONE, CA, CB as CARD, D as FOUR, _book, _holders

PAID, NAME = ("10:00:00", "出", CARD, "a1"), "合成乙"
LISTS = {"no list": (), "FOUR alone": ((FOUR, CARD, NAME),), "both": ((ONE, CARD, NAME), (FOUR, CARD, NAME)), "ONE alone": ((ONE, CARD, NAME),)}


def _case(client, make_case, rows, *books):
    """``books``: (account, the card its rows print, movements of 250.00)."""
    cid = make_case("SYN card of two books")
    members = [_book(own, card, *((clock, way, other, "250.00", {"交易流水号": serial}) for clock, way, other, serial in moves))
               for own, card, *moves in books]
    for member in (*members, *([_holders(*rows)] if rows else [])):
        accepted(client, cid, [member], scope_bank=None)
    return cid


def _found(cid):
    """(the pairs counted once, the groups that wait), by their serials."""
    pairs = db.q_raw("""select list_sort([a.trade_no,b.trade_no]) two from mirror_pairs p join flows a on a.id=p.flow_id
        join flows b on b.id=p.kept_id where p.case_id=? and p.flow_id<>p.kept_id""", [cid])
    groups = db.q_raw("""select list_sort(list(f.trade_no)) serials from mirror_groups g join mirror_group_members m on m.case_id=g.case_id
        and m.group_key=g.group_key join flows f on f.id=m.flow_id where g.case_id=? and g.verdict is null group by g.group_key""", [cid])
    return sorted("+".join(row["two"]) for row in pairs), sorted("+".join(row["serials"]) for row in groups)


def _say(cid, one, other, verdict):
    ids = [db.q_raw("select id from flows where case_id=? and trade_no=?", [cid, serial])[0]["id"] for serial in (one, other)]
    [group] = db.q_raw("select group_key from mirror_group_members where case_id=? and flow_id in (?,?) group by 1 having count(*)=2", [cid, *ids]) or [
        item for item in (*mirror_pairs.rule_groups(cid, ids), *mirror_pairs.fact_groups(cid, ids)) if set(map(int, item["member_ids"])) == set(ids)]
    mirror_pairs.decide(cid, group["group_key"], ids, verdict, analysis_snapshot.revision(cid), scope="pair")


def _restart(cid, policy=None):
    if policy:
        db.x("update mirror_state set policy=? where case_id=?", [policy, cid])
    with db._lock:
        db._con.close()
        db._con = None
    db.con()
    mirror_pairs.ensure(cid)


@pytest.mark.parametrize("rows", LISTS)
def test_a_payment_to_a_card_another_account_prints_is_not_matched_by_a_list(client, make_case, rows):
    """TWO's payment reached ONE, whose file lacks it; FOUR's receipt half a minute later is of another payment, missing in
    TWO's file. Two transfers: both count, and where the card may be FOUR's they are asked about."""
    cid = _case(client, make_case, LISTS[rows], (TWO, CA, PAID), (ONE, CARD), (FOUR, "", ("10:00:30", "进", TWO, "f1")))
    asked = [] if rows in ("no list", "ONE alone") else ["a1+f1"]
    assert _found(cid) == ([], asked)
    _restart(cid, "ledger-mirror-pairs-v81")
    assert _found(cid) == ([], asked)


@pytest.mark.parametrize("clock", ["10:00:00", "10:00:02", "10:00:30"])
def test_the_receipt_s_own_print_outweighs_the_other_account_s(client, make_case, clock):
    """Two accounts under one card: the receipt's row prints it itself, so nobody needs a list to say whose it is."""
    cid = _case(client, make_case, (), (TWO, CA, PAID), (ONE, CARD), (FOUR, CARD, (clock, "进", TWO, "f1")))
    assert _found(cid) == (["a1+f1"], [])


def test_another_row_s_print_does_not(client, make_case):
    """FOUR prints the card on another day's row; the receipt's own row prints none."""
    cid = _case(client, make_case, LISTS["both"], (TWO, CA, PAID), (ONE, CARD), (FOUR, "", ("10:00:30", "进", TWO, "f1")), (FOUR, CARD))
    assert _found(cid) == ([], ["a1+f1"])


NUMBER = "31415926535897932384"


@pytest.mark.parametrize("prints", ["", CARD], ids=["FOUR prints none", "FOUR prints it"])
@pytest.mark.parametrize("clock, number, third", [("10:00:00", NUMBER, False), ("10:00:02", NUMBER, False), ("10:00:00", NUMBER, True),
                                                  ("10:00:00", "20410315100000", False)],
                         ids=["one second", "two seconds apart", "on a third record", "only the time"])
def test_a_bank_number_that_may_prove_the_transfer_folds_as_before(client, make_case, monkeypatch, prints, clock, number, third):
    more = [("15:00:00", "出", "", number)] if third else []
    cid = _case(client, make_case, LISTS["both"], (TWO, CA, (*PAID[:3], number)), (ONE, CARD, *more), (FOUR, prints, (clock, "进", TWO, number)))
    now = _found(cid)
    pair = f"{number}+{number}"
    monkeypatch.setattr(mirror_doubts, "card_of_two_books", lambda *_: set())
    db.x("update mirror_state set policy='ledger-mirror-pairs-v81' where case_id=?", [cid])
    mirror_pairs.ensure(cid)
    before = _found(cid)
    if prints or clock == "10:00:00" and number == NUMBER and not third:
        assert now == before == ([pair], [])
    else:
        assert now == ([], [pair])


def test_a_number_of_a_book_that_numbers_batches_proves_nothing_though_its_other_payments_name_the_card(client, make_case):
    cid = make_case("SYN batch numbers to a card")
    batch = [("08:00:00", "出", CARD, amount, {"交易流水号": NUMBER[::-1]}) for amount in ("41.00", "42.00")]
    for member in (_book(TWO, CA, *batch, ("10:00:00", "出", CARD, "300.00", {"交易流水号": NUMBER})), _book(ONE, CARD),
                   _book(FOUR, "", ("10:00:00", "进", TWO, "300.00", {"交易流水号": NUMBER})), _holders((FOUR, CARD, NAME))):
        accepted(client, cid, [member], scope_bank=None)
    assert _found(cid) == ([], [f"{NUMBER}+{NUMBER}"])


@pytest.mark.parametrize("rows", LISTS)
def test_a_card_one_book_alone_prints_still_matches(client, make_case, rows):
    cid = _case(client, make_case, LISTS[rows], (TWO, CA, PAID), (ONE, CARD, ("10:00:03", "进", TWO, "r1")), (FOUR, ""))
    if rows != "FOUR alone":  # There the list and the rows contradict each other, as before.
        assert _found(cid) == (["a1+r1"], [])


@pytest.mark.parametrize("clock", ["10:00:03", "11:30:00"], ids=["seconds", "same day"])
def test_told_apart_from_the_listed_account_s_receipt_a_payment_is_asked_about_with_the_other(client, make_case, clock):
    """The list gives the card to FOUR alone; the payment reached ONE."""
    books = (TWO, CA, PAID), (ONE, "", (clock, "进", TWO, "r1")), (FOUR, "", ("10:00:04", "进", TWO, "f1"))
    cid = _case(client, make_case, LISTS["FOUR alone"], *books)
    before = _found(cid)
    _say(cid, "a1", "f1", "separate")
    after = _found(cid)
    assert after[0] == [] and any({"a1", "r1"} <= set(group.split("+")) for group in after[1])
    _restart(cid)
    assert _found(cid) == after
    # The answer taken back, all stands as it stood.
    _say(cid, "a1", "f1", "open")
    assert _found(cid) == before
    # Told apart again, the user finds the payment's own receipt; the list does not outweigh that.
    _say(cid, "a1", "f1", "separate")
    _say(cid, "a1", "r1", "same")
    assert _found(cid) == (["a1+r1"], [])
    _restart(cid)
    assert _found(cid) == (["a1+r1"], [])


def test_told_apart_with_no_other_receipt_nothing_more_is_asked(client, make_case):
    cid = _case(client, make_case, LISTS["FOUR alone"], (TWO, CA, PAID), (ONE, ""), (FOUR, "", ("10:00:04", "进", TWO, "f1")))
    assert _found(cid) == (["a1+f1"], [])
    _say(cid, "a1", "f1", "separate")
    assert _found(cid) == ([], [])
