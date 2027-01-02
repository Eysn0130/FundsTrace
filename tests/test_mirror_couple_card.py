"""The like questions of two books stand on one card, and one answer is stored for each of them by itself (v100). Every number is synthetic."""
import pytest

from app import analysis_snapshot, db, mirror_couple_card, mirror_pairs
from test_mirror_couples import _books, _counted, _open, _waiting
from test_mirror_same_number import _case
from test_mirror_second_review import book
from test_cross_source_support import register
from test_mirror_mutual import HEAD


def _card(client, cid, group):
    """The card as the review of one of its rows brings it."""
    row = group["member_ids"][0]
    context = client.get(f"/api/context/{row}", params={"case_id": cid, "review": "true", "canvas_id": 0}).raise_for_status().json()
    [shown] = [one for one in context["mirror_groups"] if one["group_key"] == group["group_key"]]
    return shown.get("couple")


def _pairs(card):
    return [{"group_key": item["group_key"], "payer_id": item["payer"]["id"], "payee_id": item["payee"]["id"]} for item in card["items"]]


def _answer(client, cid, key, pairs, verdict, revision=None):
    return client.post(f"/api/v1/cases/{cid}/mirror-couple-decisions", json={
        "group_key": key, "pairs": pairs, "verdict": verdict, "analysis_revision": revision or analysis_snapshot.revision(cid)})


def test_one_answer_settles_all_but_those_left_out_and_each_is_taken_back_alone(client, make_case):
    cid = _case(client, make_case, *_books())
    group = _open(cid)[0]
    card = _card(client, cid, group)
    assert (card["total"], card["moment"]) == (6, True) and card["items"][0]["group_key"] == group["group_key"]
    assert all(item[side]["source_file"] and item[side]["source_row"] and item[side]["amount"] and item[side]["trade_time"]
               for item in card["items"] for side in ("payer", "payee"))
    assert _counted(cid) == 16  # Nothing is counted once before the answer.
    *picked, left_out = _pairs(card)
    revision = analysis_snapshot.revision(cid)
    done = _answer(client, cid, group["group_key"], picked, "same").raise_for_status().json()
    assert done["decisions"] == 5 and _counted(cid) == 11 and _waiting(cid) == 2
    assert [one["group_key"] for one in _open(cid)] == [left_out["group_key"]] and _card(client, cid, _open(cid)[0]) is None
    # A second click of the same card changes nothing.
    assert _answer(client, cid, group["group_key"], picked, "same", revision).status_code == 409
    assert _answer(client, cid, group["group_key"], picked, "same").status_code == 409
    assert db.q_raw("select count(*) n from mirror_decisions where case_id=?", [cid]) == [{"n": 5}]
    [one] = mirror_pairs.fact_groups(cid, [int(picked[2]["payer_id"])])
    client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={"group_key": one["group_key"], "member_ids": one["member_ids"], "verdict": "open",
                                                              "analysis_revision": analysis_snapshot.revision(cid)}).raise_for_status()
    assert _counted(cid) == 12 and _waiting(cid) == 4


def test_two_payments_each_closes_the_questions(client, make_case):
    cid = _case(client, make_case, *_books())
    group = _open(cid)[0]
    _answer(client, cid, group["group_key"], _pairs(_card(client, cid, group)), "separate").raise_for_status()
    assert _counted(cid) == 16 and _waiting(cid) == 0


def test_a_file_withdrawn_takes_only_its_own_pairs_away(client, make_case):
    """The receipts came in two files: without the second, the three answers about its rows rest, and stand again once it is back."""
    one, two = _books()
    cid = make_case("SYN receipts in two files")
    register(client, cid, book("one.csv", one, head=HEAD))
    register(client, cid, book("two.csv", two[:4], head=HEAD))
    batch = register(client, cid, book("three.csv", two[4:], head=HEAD))["batch_id"]
    group = _open(cid)[0]
    _answer(client, cid, group["group_key"], _pairs(_card(client, cid, group)), "same").raise_for_status()
    assert _counted(cid) == 10 and _waiting(cid) == 0
    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    assert len(db.q_raw("select 1 from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])) == 3 and _waiting(cid) == 0
    register(client, cid, book("three.csv", two[4:], head=HEAD))
    assert _counted(cid) + _waiting(cid) // 2 == 10 + _waiting(cid)


def test_questions_that_rest_on_something_else_are_not_on_the_card(client, make_case):
    """Two of the six stand a minute apart: they make a card of their own, and no answer may reach from one card to the other."""
    one, two = _books()
    for row in two[1:3]:
        row[7 if ":" in str(row[7]) else next(at for at, cell in enumerate(row) if str(cell).startswith("2041-"))] = next(
            str(cell) for cell in row if str(cell).startswith("2041-")).replace(":00:03", ":01:03")
    cid = _case(client, make_case, one, two)
    cards = {group["group_key"]: _card(client, cid, group) for group in _open(cid)}
    assert sorted((card["total"], card["moment"]) for card in cards.values()) == [(2, False)] * 2 + [(4, True)] * 4
    near, far = (next(key for key, card in cards.items() if card["moment"] is moment) for moment in (True, False))
    assert _answer(client, cid, near, _pairs(cards[far]), "same").status_code == 409 and _waiting(cid) == 12


@pytest.mark.parametrize("change", [{"neither_named": False}, {"reference_conflict": True}, {"ambiguous_accounts": True}, {"pairs": []},
                                    {"pairs": [{"gap_seconds": 121}]}, {"pairs": [{"gap_seconds": None}]}])
def test_what_keeps_a_question_off_a_card(change):
    facts = {"neither_named": True, "pairs": [{"gap_seconds": 2}]}
    assert mirror_couple_card._kind(facts) == ("moment", None, False, False) and mirror_couple_card._kind({**facts, **change}) is None
    # A question about another person's name stands on a card with its like, never with those that say nothing of a name.
    named = {"other_person": True, "pairs": [{"gap_seconds": 2}]}
    assert mirror_couple_card._kind(named) not in (None, mirror_couple_card._kind(facts))
