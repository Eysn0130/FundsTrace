"""Read-only monetary evidence for sparse components, including old and interrupted stores."""

from decimal import Decimal

import pytest

from app import confirmed_totals, mirror_pairs, same_side_pairs
from test_confirmed_copy_chains import answer, three_listings, totals
from test_cross_source_support import cold_reopen


def _read(case):
    cid = int(case)
    groups = same_side_pairs.undecided_groups(cid)
    return set(same_side_pairs.indirect_amount_overlaps(cid, groups))


def _summary(case):
    questions = confirmed_totals.Questions(int(case))
    return questions.open_part(set(questions.money))


def test_sparse_groups_need_no_reconstruction_on_a_fresh_read(client, database, make_case, monkeypatch):
    case = three_listings(client, make_case, "合成丙")
    assert totals(client, case) == (18, 225, 6, 75)
    before = _read(case)
    assert len(before) == 6
    cold_reopen(database)
    with database._lock:
        database.con()

    def unexpected(*_args):
        pytest.fail("a checked overlap index must not repeat the case-wide grouping")

    monkeypatch.setattr(same_side_pairs, "_groups", unexpected)
    with database.read_snapshot():
        assert _read(case) == before
        assert _summary(case) == {"CNY": (12, Decimal("150.00"))}


def test_old_damaged_and_foreign_indexes_replay_the_decision_barriers(client, database, make_case, monkeypatch):
    case = three_listings(client, make_case, "合成丙")
    expected = _read(case)
    assert len(expected) == 6
    stored = database.q_raw("select group_key,amount_links from same_side_groups where case_id=? order by group_key", [case])
    assert len(stored) == 6 and all(entry["amount_links"] for entry in stored)
    groups = same_side_pairs._groups
    reads = []

    def replay(cid, *args, **kwargs):
        reads.append(int(cid))
        return groups(cid, *args, **kwargs)

    monkeypatch.setattr(same_side_pairs, "_groups", replay)
    first = stored[0]["amount_links"]
    for corrupt in (None, first[:-1] + "0", first[:-1], stored[1]["amount_links"], "0" * 64 + "1"):
        reads.clear()
        database.x("update same_side_groups set amount_links=? where case_id=?", [corrupt, case])
        with database.read_snapshot():
            assert _read(case) == expected
        assert reads == [int(case)]
    # A snapshot with outstanding mirror decisions must still check the other ledger.
    for entry in stored:
        database.x("update same_side_groups set amount_links=? where case_id=? and group_key=?",
                   [entry["amount_links"], case, entry["group_key"]])
    reads.clear()
    original = mirror_pairs._standing

    def standing(cid):
        facts, rows, decisions = original(cid)
        return {**facts, frozenset((90000001, 90000002)): ("separate", 1)}, rows, decisions

    monkeypatch.setattr(mirror_pairs, "_standing", standing)
    with database.read_snapshot():
        assert _read(case) == expected
    assert reads == [int(case)]


def test_old_groups_migrate_without_changing_the_rows_or_answers(client, database, make_case):
    case = three_listings(client, make_case, "合成丙")
    before = same_side_pairs.undecided_groups(int(case))
    # This disposable case deliberately models a store created by the preceding writer.
    database.x("alter table same_side_groups drop column amount_links")
    cold_reopen(database)
    with database._lock:
        database.con()
    assert same_side_pairs.undecided_groups(int(case)) == before
    assert _summary(case) == {"CNY": (12, Decimal("150.00"))}
    assert totals(client, case) == (18, 225, 6, 75)


def test_withdrawing_a_separation_recomputes_the_existing_group(client, database, make_case):
    case = three_listings(client, make_case, "合成甲")
    assert not _read(case)
    group = same_side_pairs.undecided_groups(int(case))[0]
    pair = group["open_pairs"][0]
    answer(client, case, group, pair, "separate")
    assert _read(case) == set()
    assert totals(client, case)[2] == 7
    answer(client, case, group, pair, "open")
    assert totals(client, case) == (18, 225, 6, 75)
    assert not _read(case)


def test_mask_is_bound_to_the_case_edge_set_policy_and_answers(monkeypatch):
    stamp = same_side_pairs._amount_stamp
    edges = [(1, 2), (2, 3)]
    base = stamp(1, "g", edges, "1")
    assert base == stamp(1, "g", list(reversed(edges)), "1")
    assert base != stamp(1, "g", edges, "0")
    assert base != stamp(1, "h", edges, "1")
    assert base != stamp(1, "g", [(1, 2), (1, 3)], "1")
    assert base != stamp(2, "g", edges, "1")
    monkeypatch.setattr(same_side_pairs, "POLICY", "new-policy")
    assert base != stamp(1, "g", edges, "1")


def test_stored_projection_never_partial_when_a_fold_appears_late(monkeypatch):
    monkeypatch.setattr(same_side_pairs, "_conflicts", lambda *_: None)
    live = [("a", 1, 2, "same", None), ("a", 2, 3, "same", None)]
    extra = [("a", 3, 4, "same", "counted")]
    other = [("b", 8, 9, "same", None), ("b", 9, 10, "same", None)]
    # The group following a rejected index must still be processed in full.
    result = same_side_pairs._amount_index(1, iter(live + extra + other), {4: 3}, {}, None, None)
    assert set(result) == {"b"}
    assert result["b"] == same_side_pairs._amount_stamp(1, "b", [(8, 9), (9, 10)], "1") + "1"
