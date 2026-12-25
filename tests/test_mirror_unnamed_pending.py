"""A record that names no other account waits with the opposite record that names its account (v49).

A pays B 43 at 10:00:00. One ledger writes the other's account; the other leaves the cell empty. Counted apart in
silence, the transfer would be two with nothing to say so.
"""
import pytest

from app import db, mirror_pairs
from test_cross_source_support import register
from test_mirror_mutual import A, B, C, NAMES, OTHER, _rules
from app.services.decisions import pair_group
from test_mirror_pending_groups import decide
from test_product_card_queue import _settled, local
from test_trace_review import review
from test_mirror_recheck_fixes import track_all
from test_mirror_same_number import AFTER, AT, BEFORE, GOT, NUMBER, PAID, SPENT, _case, _row


def _blank(row, name="", **change):
    row = [*row[:3], "", name, *row[5:]]
    for index, value in change.items():
        row[int(index[1:])] = value
    return row


def _groups(cid):
    return [sorted(int(value) for value in group["members"].split(",")) for group in db.q_raw(
        """select string_agg(flow_id::varchar,',' order by flow_id) members from mirror_group_members where case_id=?
           group by group_key order by 1""", [cid])]


def _flows(cid):
    return [row["id"] for row in db.q_raw("select id from flows where case_id=? and amount=43 order by id", [cid])]


LATER = {"_0": "2041-03-15 10:01:30", "_9": "SYN-Z105"}


@pytest.mark.parametrize("ours,theirs", [
    ([BEFORE, _blank(PAID), AFTER], [GOT, SPENT]),
    ([BEFORE, PAID, AFTER], [_blank(GOT), SPENT]),
    ([BEFORE, PAID, AFTER], [_blank(GOT, **LATER), SPENT]),
    ([BEFORE, PAID, AFTER], [_blank(GOT, NAMES[A]), SPENT]),
    ([BEFORE, PAID, AFTER], [_blank(GOT, "合成别人"), SPENT]),  # One serial, whatever name.
])
@pytest.mark.parametrize("answer", [None, "same", "separate"])
def test_the_two_records_wait_together_until_answered(client, make_case, ours, theirs, answer):
    cid = _case(client, make_case, ours, theirs)
    pair = _flows(cid)
    assert _rules(cid) == [] and _groups(cid) == [pair]
    graph = track_all(client, cid)
    [group] = graph["mirror_pending"]
    assert sorted(map(int, group["member_ids"])) == pair
    [edge] = [edge for edge in graph["edges"] if (edge["source"], edge["target"]) == (A, B)]
    assert (edge["cnt"], edge["total"]) == (1, "43.00")
    flows = lambda: client.get(f"/api/v1/cases/{cid}/stats").json()["flows"]
    before = flows()
    if answer:
        assert decide(client, cid, group, answer).status_code == 200
        graph = track_all(client, cid)
        assert not graph["mirror_pending"] and flows() == before - (answer == "same")
        # The record that names both accounts keeps the money on its line.
        [edge] = [edge for edge in graph["edges"] if (edge["source"], edge["target"]) == (A, B)]
        assert (edge["cnt"], edge["total"]) == (1, "43.00")


@pytest.mark.parametrize("ours,theirs", [
    ([BEFORE, PAID, AFTER], [_blank(GOT, _0="2041-03-15 10:02:01"), SPENT]),
    ([BEFORE, PAID, AFTER], [_blank(GOT, _6="43.01"), SPENT]),
    ([BEFORE, PAID, AFTER], [_blank(GOT, _8="USD"), SPENT]),
    ([BEFORE, PAID, AFTER], [_blank(PAID, _1=B, _2=NAMES[B]), SPENT]),  # Both pay.
    ([BEFORE, PAID, AFTER], [_blank(GOT, "合成别人", **LATER), SPENT]),  # Another's name, another number.
    ([BEFORE, _blank(PAID), AFTER], [_blank(GOT), SPENT]),  # Nothing names either.
])
def test_records_that_do_not_meet_ask_nothing(client, make_case, ours, theirs):
    cid = _case(client, make_case, ours, theirs)
    assert _rules(cid) == [] and _groups(cid) == []


def test_one_that_two_ledgers_name_waits_with_both_and_is_paired_with_none(client, make_case):
    cid = _case(client, make_case, [BEFORE, _blank(PAID), AFTER], [GOT, SPENT], [_row(C, A, 1, balance="43.00", number="SYN-Z205")])
    assert _groups(cid) == [_flows(cid)]
    [facts] = db.q_raw("select facts_json from mirror_groups where case_id=?", [cid])
    assert '"pair_count": 0' in facts["facts_json"]


def test_one_whose_counterpart_is_settled_asks_nothing(client, make_case):
    # B's receipt folds with A's own payment; the unnamed one a minute later is another.
    cid = _case(client, make_case, [BEFORE, PAID, _blank(PAID, _0="2041-03-15 10:01:00", _7="914.00", _9="SYN-Z007"), _row(A, OTHER, -1, "2041-03-16 09:00:00", "7.00", "907.00", "SYN-Z006")],
                [GOT, SPENT])
    assert _rules(cid) == ["serial"] and _groups(cid) == []


@pytest.mark.parametrize("anchor", [0, 1])
def test_the_background_check_asks_about_the_pair_and_folds_nothing_unproved(client, make_case, local, monkeypatch, anchor):
    monkeypatch.setattr(pair_group, "MODEL_PATH", True)
    cid = _case(client, make_case, [BEFORE, PAID, AFTER], [_blank(GOT), SPENT])
    [position] = pair_group.feed(cid)
    runtime = local()
    card = review(client, cid, _flows(cid)[anchor])
    assert card["review"]["model_check"]["position"] == position
    # No proof reads a record that names nobody, so no model is asked: the user's dot stays.
    assert _settled(client, cid, "pair")["reason"] == "pair_shape_unsupported" and not runtime.seen
    assert _rules(cid) == [] and _groups(cid) == [_flows(cid)]


def test_a_payment_judged_one_of_two_copies_keeps_its_money_on_the_line_that_names_both(client, make_case):
    from test_same_side_mirror_b2 import PAYEE, PAYER
    from test_same_side_pending import _decide
    cid = make_case("Synthetic copies that name nobody")
    register(client, cid, (PAYER[0], PAYER[1].replace(b",SYN-B-0002,", b",,")))
    register(client, cid, PAYEE)
    assert _decide(client, cid, [("payer.csv", 2), ("payer.csv", 3)], "same").status_code == 200
    graph = track_all(client, cid)
    [group] = graph["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    graph = track_all(client, cid)
    assert not graph["mirror_pending"]
    assert [(edge["source"], edge["target"], edge["cnt"], edge["total"]) for edge in graph["edges"]] == [
        ("SYN-A-0001", "SYN-B-0002", 1, "100.00")]


@pytest.mark.parametrize("written", ["不详", "-", ""])
def test_a_placeholder_never_becomes_a_card_of_the_account(client, make_case, written):
    cid = _case(client, make_case, [BEFORE, PAID, AFTER], [_blank(GOT, NAMES[A], _3=written), SPENT])
    [group] = track_all(client, cid)["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    assert db.q_raw("select * from mirror_card_aliases where case_id=?", [cid]) == []


def test_only_ledgers_whose_record_still_waits_are_counted(client, make_case):
    # Two ledgers name A at that time; B's record folds with A's own payment, and C's alone is left to answer the other.
    cid = _case(client, make_case, [BEFORE, PAID, _blank(PAID, _0="2041-03-15 10:01:00", _7="914.00", _9="SYN-Z007"), _row(A, OTHER, -1, "2041-03-16 09:00:00", "7.00", "907.00", "SYN-Z006")],
                [GOT, SPENT], [_row(C, A, 1, balance="43.00", number="SYN-Z205")])
    assert _rules(cid) == ["serial"]
    [group] = db.q_raw("select facts_json from mirror_groups where case_id=?", [cid])
    assert '"pair_count": 1' in group["facts_json"] and "ambiguous_accounts" not in group["facts_json"]
