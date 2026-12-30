"""A card that several accounts print is no single one's, and a list explains a card no longer once the user told its match apart (v86).
Synthetic data only."""
import pytest

from app import analysis_snapshot, db, mirror_pairs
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


@pytest.mark.parametrize("prints", ["", CARD], ids=["FOUR prints none", "FOUR prints it too"])
@pytest.mark.parametrize("rows", LISTS)
def test_a_payment_to_a_card_of_two_accounts_is_not_matched_to_one_of_them(client, make_case, rows, prints):
    """TWO's payment reached ONE, whose file lacks it; FOUR's receipt half a minute later is of another payment, missing in
    TWO's file. Two transfers: both count, and where the card may be FOUR's they are asked about."""
    cid = _case(client, make_case, LISTS[rows], (TWO, CA, PAID), (ONE, CARD), (FOUR, prints, ("10:00:30", "进", TWO, "f1")))
    asked = [] if not prints and rows in ("no list", "ONE alone") else ["a1+f1"]
    assert _found(cid) == ([], asked)
    _restart(cid, "ledger-mirror-pairs-v81")
    assert _found(cid) == ([], asked)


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
