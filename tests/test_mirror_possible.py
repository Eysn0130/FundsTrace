"""The pairs nobody is asked about, because chance alone brings as many together, are listed by their two books, and the user may
join them there (v100). Every number is synthetic."""
import pytest

from app import analysis_snapshot, db, mirror_pairs
from test_mirror_couples import A, B, NAMES, X, _counted, _open, _strangers, _waiting
from test_mirror_same_number import _case


def _list(client, cid, **more):
    return client.get(f"/api/v1/cases/{cid}/mirror-possible", params=more).raise_for_status().json()


def _answer(client, cid, pairs, verdict="same", revision=None):
    return client.post(f"/api/v1/cases/{cid}/mirror-possible-decisions", json={
        "pairs": [{"payer_id": pair["payer"]["id"], "payee_id": pair["payee"]["id"]} for pair in pairs], "verdict": verdict,
        "analysis_revision": revision or analysis_snapshot.revision(cid)})


def _joined(cid):
    return db.q_raw("select count(*) n from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])[0]["n"]


def test_what_is_not_asked_is_listed_and_can_be_joined_and_taken_back(client, make_case):
    """Three pairs twenty to fifty seconds apart, each row with a number nobody knows."""
    one, two = _strangers(20, 35, 50)
    # Three days with one pair of numbers would be a relation, which is asked about: the last payment writes another.
    one[-2] = [X[:-1] + "9" if value == X else value for value in one[-2]]
    cid = _case(client, make_case, one, two)
    found, counted = _list(client, cid), _counted(cid)
    [couple] = found["items"]
    assert (found["total"], found["couples"], couple["total"]) == (3, 1, 3) and [book["account"] for book in couple["books"]] == sorted((A, B))
    assert all(pair[side]["source_file"] and pair[side]["source_row"] and pair["payer_account"] == A for pair in couple["pairs"] for side in ("payer", "payee"))
    # No question, no mark, both sides count.
    assert _open(cid) == [] and counted == len(db.q_raw("select 1 from flows where case_id=?", [cid]))
    first, second, third = couple["pairs"]
    revision = analysis_snapshot.revision(cid)
    assert _answer(client, cid, [first, second]).raise_for_status().json()["decisions"] == 2
    assert _counted(cid) == counted - 2 and _joined(cid) == 2 and _open(cid) == []
    # The number it writes is read on that row alone.
    assert db.q_raw("select 1 from mirror_card_aliases where case_id=?", [cid]) == []
    left = _list(client, cid)
    assert left["total"] == 1 and left["items"][0]["pairs"][0]["payer"]["id"] == third["payer"]["id"]
    # Changed since, or answered already.
    assert _answer(client, cid, [third], revision=revision).status_code == _answer(client, cid, [first]).status_code == 409
    [one] = [group for group in mirror_pairs.fact_groups(cid, [int(first["payer"]["id"])])]
    client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={"group_key": one["group_key"], "member_ids": one["member_ids"], "verdict": "open",
                                                              "analysis_revision": analysis_snapshot.revision(cid)}).raise_for_status()
    assert _list(client, cid)["total"] == 2 and _counted(cid) == counted - 1


def test_two_payments_leave_the_list(client, make_case):
    cid = _case(client, make_case, *_strangers(20, 35))
    pairs = _list(client, cid)["items"][0]["pairs"]
    _answer(client, cid, pairs[:1], "separate").raise_for_status()
    assert _list(client, cid)["total"] == 1 and _joined(cid) == 0


@pytest.mark.parametrize("gaps, more, waiting, listed", [
    ((0,), {}, 2, 0), ((4,), {"ours": ""}, 2, 0), ((30,), {"ours": ""}, 0, 1), ((90,), {}, 0, 1), ((30,), {"ours": "", "theirs": ""}, 0, 1),
    ((30,), {"names": ("欧阳戊己", "")}, 0, 0), ((30,), {"names": (NAMES[B], "")}, 2, 0),
    # One account on both rows is a third's.
    ((30,), {"ours": "93000000000000000009", "theirs": "93000000000000000009"}, 0, 0),
], ids=["same-second-asked", "one-number-asked", "one-number-further-off", "ninety-seconds", "nobody-named", "another-name", "holder-named", "one-third-account"])
def test_a_pair_is_asked_about_or_listed_or_neither_never_both(client, make_case, gaps, more, waiting, listed):
    cid = _case(client, make_case, *_strangers(*gaps, **more))
    assert (_waiting(cid), _list(client, cid)["total"]) == (waiting, listed)


def test_one_receipt_cannot_be_joined_with_two_payments(client, make_case):
    cid = _case(client, make_case, *_strangers(20))
    [pair] = _list(client, cid)["items"][0]["pairs"]
    other = {"payer": pair["payer"], "payee": {"id": str(int(pair["payee"]["id"]) + 1)}}
    assert _answer(client, cid, [pair, other]).status_code == 409 and _joined(cid) == 0
