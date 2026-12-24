"""Payments and receipts of two books that could be exchanged fold together, counted and never matched (v41).

A pays 43 to B twice or more within two minutes. How many transfers they are is certain where one book is whole; which
receipt is whose is not, and nothing the product shows may say so."""
from datetime import datetime, timedelta

import pytest

from app import analytics, db, mirror_mutual, mirror_pairs
from app.services import case_database
from test_cross_source_support import register
from test_mirror_mutual import A, B, C, EARLY, LOST, P, R, UNPAID, UNRECEIVED, _case, _ledger, _rules
from test_mirror_second_review import HEAD, book
from test_ledger_mirror_pairs import listing

GROUP = mirror_mutual.GROUP_RULE
LATER = [("10:00:00", B, -43), ("10:01:40", B, -43)], [("10:00:05", A, 43), ("10:01:45", A, 43)]
TWO = [P, ("10:01:00", B, -43)], [R, ("10:01:05", A, 43)]


def _groups(cid):
    """The clocks of each group's records."""
    found = {}
    for row in db.q_raw("""select g.group_key,strftime(f.trade_time,'%H:%M:%S') clock from mirror_fold_groups g
            join effective_flows f on f.case_id=g.case_id and f.id=g.flow_id where g.case_id=?""", [cid]):
        found.setdefault(row["group_key"], []).append(row["clock"])
    return sorted(sorted(clocks) for clocks in found.values())


@pytest.mark.parametrize("ours,theirs,rules,groups", [
    (*TWO, [GROUP] * 2, [["10:00:00", "10:00:05", "10:01:00", "10:01:05"]]),
    # All of one written time.
    ([P] * 3, [R] * 3, [GROUP] * 3, [["10:00:00"] * 3 + ["10:00:05"] * 3]),
    # Far from the two that may be exchanged stands one that may not.
    ([*TWO[0], ("11:00:00", B, -43)], [*TWO[1], ("11:00:05", A, 43)], [mirror_mutual.RULE] + [GROUP] * 2,
     [["10:00:00", "10:00:05", "10:01:00", "10:01:05"]]),
    # Two groups of their own.
    ([*TWO[0], ("11:00:00", B, -43), ("11:00:09", B, -43)], [*TWO[1], ("11:00:05", A, 43), ("11:00:14", A, 43)],
     [GROUP] * 4, [["10:00:00", "10:00:05", "10:01:00", "10:01:05"], ["11:00:00", "11:00:05", "11:00:09", "11:00:14"]]),
    # The clocks leave one matching only, though the pairs stand close.
    ([P, ("10:01:30", B, -43)], [("09:59:35", A, 43), ("10:03:00", A, 43)], [mirror_mutual.RULE] * 2, []),
])
@pytest.mark.parametrize("whole", [A, B])
def test_as_many_payments_as_receipts_are_that_many_transfers(client, make_case, ours, theirs, rules, groups, whole):
    cid = _case(client, make_case, ours, theirs, whole=(whole,))
    assert _rules(cid) == sorted(rules) and _groups(cid) == groups
    assert sum(1 for item in listing(client, cid)["items"] if item["amount"] == "43.00" and item["mirror_role"] != "folded") == len(rules)


@pytest.mark.parametrize("ours,theirs,whole", [
    # One more payment, or receipt.
    ([*TWO[0], ("10:01:30", B, -43)], TWO[1], (A,)), (TWO[0], [*TWO[1], ("2041-03-20 10:00:00", A, 43)], (B,)),
    # Neither book writes balances.
    (*TWO, ()),
    # Each book lacks the other half of a transfer: three were made, and each writes two.
    ([("09:59:00", B, -43, LOST), *TWO[0]], [R, ("10:01:05", A, 43), ("10:02:30", A, 43, LOST)], (A, B)),
    # And where the same amount in and out at the outer time would make up for the missing one.
    ([*EARLY, UNPAID, *TWO[0]], [*TWO[1], UNRECEIVED], (A,)),
    # One book lacks a row beside the last of them.
    ([*TWO[0], ("10:00:30", C, -7, LOST)], TWO[1], (A,)),
    # The amount came back at once and left again, beside one of them.
    ([*TWO[0], ("10:01:10", C, 43), ("10:01:20", C, -43)], TWO[1], (A,)),
    # Only the last receipt may be the first sent on and come again; only the first payment may have come back and gone.
    (TWO[0], [*TWO[1], ("10:00:50", C, -43, {"name": ""})], (A,)),
    ([*TWO[0], ("10:00:20", C, 43, {"name": ""})], TWO[1], (A,)),
    # C's book, below, writes a payment near them that A's lacks.
    (*LATER, (B,)),
])
def test_a_group_that_may_hide_another_transfer_waits_whole(client, make_case, ours, theirs, whole):
    cid = _case(client, make_case, ours, theirs, whole=whole)
    if ours is LATER[0]:
        assert _rules(cid) == [GROUP] * 2
        register(client, cid, book("third.csv", _ledger(C, [("10:11:00", A, 43)]), head=HEAD))
    assert _rules(cid) == [] and _groups(cid) == []


def _context(client, cid, flow_id):
    response = client.get(f"/api/context/{flow_id}", params={"case_id": cid, "review": True, "canvas_id": 0})
    response.raise_for_status()
    return response.json()


def test_nothing_shown_says_which_receipt_is_whose(client, make_case):
    cid = _case(client, make_case, *TWO)
    items = [item for item in listing(client, cid)["items"] if item["amount"] == "43.00"]
    assert sorted(item["mirror_role"] for item in items) == ["folded", "folded", "kept", "kept"]
    assert {item.get("mirror_peer_id") for item in items} == {None}
    card = _context(client, cid, items[0]["id"])
    [group] = card["mirror_groups"]
    assert group["verdict"] == "same" and len(group["payer_ids"]) == len(group["payee_ids"]) == 2
    assert group["facts"]["pairs"] == [] and group["facts"]["pair_count"] == 2 and "times" not in group["facts"]
    assert set(group["member_ids"]) == {item["id"] for item in items} <= {str(row["id"]) for row in card["rows"]}
    assert {row.get("mirror_peer_id") for row in card["rows"]} == {None}
    # The case tables name the group, and its records' own times stay their own.
    with db.read_lock():
        rows = db.q_raw(case_database._PAIRS_SQL, [cid])
    assert [(row["kind"], row["basis"], row["group_key"]) for row in rows] == [("两侧账本同组", GROUP, group["group_key"])] * 2
    flows = db.q_raw("select * from effective_flows where case_id=? and amount=43 and id in "
                     "(select kept_id from mirror_pairs where case_id=?)", [cid, cid])
    for row in flows:
        row["id"], row["observation_count"] = str(row["id"]), 2
    analytics._load_ledger_clocks(cid, flows, analytics._fact_members(cid, flows, partial=True))
    for row in flows:
        other = B if row["self_account"] == A else A
        assert analytics._ledger_clock(row, row["self_account"]) and analytics._ledger_clock(row, other) is None


def test_the_user_may_answer_the_whole_group_separate(client, make_case):
    cid = _case(client, make_case, *TWO)
    [first, *_] = [item["id"] for item in listing(client, cid)["items"] if item["amount"] == "43.00"]
    card = _context(client, cid, first)
    [group] = card["mirror_groups"]

    def answer(verdict):
        return client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
            "group_key": group["group_key"], "member_ids": group["member_ids"], "verdict": verdict,
            "analysis_revision": client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]})
    assert answer("same").status_code == 409 and _rules(cid) == [GROUP] * 2
    answer("separate").raise_for_status()
    assert _rules(cid) == [] and _groups(cid) == []


def test_what_is_known_of_a_pair_leaves_fewer_to_exchange():
    """Three payments at 0, 60 and 120 seconds, each with a receipt 5 seconds later."""
    start = datetime(2041, 3, 15, 10)
    pairs = [({"id": 2 * n}, {"id": 2 * n + 1}) for n in range(3)]
    reach = {2 * n + side: (start + timedelta(seconds=60 * n + 5 * side),) * 2 for n in range(3) for side in (0, 1)}
    one = lambda index, apart=(), known=(): mirror_pairs._exchangeable(pairs, reach, set(map(frozenset, apart)), known, index)  # noqa: E731
    assert [one(index) for index in range(3)] == [[0, 1, 2]] * 3
    # The first receipt is not the second payment's, nor the third's: the first pair stands alone.
    assert [one(index, apart=[(2, 1), (4, 1)]) for index in range(3)] == [[0], [1, 2], [1, 2]]
    # With the second pair known, the first and the third stand too far apart to exchange.
    assert [one(index, known=[1]) for index in range(3)] == [[0], [1], [2]]
