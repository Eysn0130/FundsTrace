"""Book-wide consumers must preserve answers without writing a pair matrix."""
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from app import account_identity, account_keys, mirror_pairs as mirror, same_side_pairs
from test_mirror_history_admission import _add, _view, wide_answer


def test_package_names_only_decisions_with_a_current_pair(wide_answer):
    assert mirror.valid_decision_ids(1) == ["answer-0", "answer-4", "answer-5", "answer-6"]


def test_same_side_conflict_respects_the_other_ledgers_current_answers(wide_answer):
    classes = SimpleNamespace(find=lambda i: i, members=lambda i: [i])

    def conflict(a, b):
        return same_side_pairs._mirror_conflict(1, [], {}, classes, a, b, set())

    assert conflict(1, 2) is None  # Its old user answer was displaced.
    assert conflict(1, 3) is not None
    assert conflict(3, 4) is not None


def test_one_trace_anchor_gets_all_its_own_standing_answers(monkeypatch, wide_answer):
    n = wide_answer
    monkeypatch.setattr(mirror, "same_side_representatives", lambda _: {})
    monkeypatch.setattr(mirror, "_pair_group", lambda _, rows, tag, facts:
                        {"members": [r["id"] for r in rows], "relation": tag, "facts": facts})
    found = mirror.fact_groups(1, [1])
    assert [item["members"] for item in found] == [[1, i] for i in range(n + 2, 2 * n + 1)]
    assert all(r["relation"] == "separate" for r in found)


def test_rebuild_asks_about_the_full_active_side_of_an_old_negative(monkeypatch):
    n = 4096
    history = {}
    _add(history, "separate", range(1, n + 1), range(n + 1, 2 * n + 1))
    # 1 is held by a confirmed event. 2 is read on 1 and 4 on 3. No
    # exclusion touching the first payment may apply while it is held.
    rows = {i: {"id": i, "shaped": True, "confirmed": i == 1} for i in range(1, 2 * n + 1)}
    _view(monkeypatch, history, rows)
    monkeypatch.setattr(account_keys, "refresh", lambda _: False)
    monkeypatch.setattr(account_identity, "as_written", lambda _: nullcontext())
    monkeypatch.setattr(mirror, "_judged_cards", lambda _: False)
    monkeypatch.setattr(mirror, "same_side_representatives", lambda _: {2: 1, 4: 3})
    monkeypatch.setattr(mirror._Classes, "stable", lambda *_: {})

    class ReadProofs(Exception):
        pass

    def reached(_, held, apart, classes, **options):
        expanded = classes.expand(apart)
        assert not held
        assert not any(frozenset((i, n + 1)) in expanded for i in (1, 2))
        assert all(frozenset((i, n + 1)) in expanded for i in (3, 4, n))
        assert frozenset((n, n * 2)) in expanded
        assert frozenset((n, n - 1)) not in expanded
        assert mirror._Rules((), expanded).members == set(range(3, 2 * n + 1))
        raise ReadProofs()

    def expanded(*_):
        raise AssertionError("attempted full pair expansion")

    monkeypatch.setattr(mirror, "pair_facts", expanded)
    monkeypatch.setattr(mirror, "proved", reached)
    with pytest.raises(ReadProofs):
        mirror.rebuild(1)


def _read_back(monkeypatch, history, rows, kept):
    from itertools import combinations

    _view(monkeypatch, history, rows)
    monkeypatch.setattr(mirror, "same_side_representatives", lambda _: kept)
    monkeypatch.setattr(mirror._Classes, "stable", lambda *_: {})
    classes = mirror._Classes(1)
    # Exhaustive reference on this tiny book. Compare verdict *and*
    # provenance, even when two answers give the same final money.
    facts, records, decisions = mirror._standing(1)
    original = mirror._answers(1)
    assert original.active_keys() == sorted({key for tag, key in facts.values()})
    for wanted in ({1}, {2, 4, 6}, set(rows), set(), {42}):
        assert list(original.named(wanted)) == sorted(
            ((p, value) for p, value in facts.items() if p & wanted), key=lambda item: sorted(item[0]))
    expected, expected_rows, _ = mirror._onto_representatives(1, facts, records, decisions, classes)
    mapped, current, _ = mirror._payments(1, original, classes)
    assert all(current[i] == value for i, value in expected_rows.items())
    for a, b in combinations(rows, 2):
        pair = frozenset((a, b))
        assert original.get(pair) == facts.get(pair)
        assert mapped.get(pair) == expected.get(pair)
    together, _, _, held = mirror._rebuild_answers(1, classes)
    assert together == {pair: item for pair, item in expected.items() if item[0] == "same"}
    apart = classes.expand(pair for pair, (tag, _) in expected.items() if tag == "separate"
                           and all(expected_rows[i]["shaped"] and not expected_rows[i]["confirmed"] for i in pair))
    expanded = classes.expand(held)
    assert mirror._Rules((), expanded).members == {i for pair in apart for i in pair}
    for selected in (set(rows), {1, 2, 3, 4, 5}, set(rows) - set(kept), {1}, set()):
        want = {p for p in apart if p <= selected}
        assert set(mapped.members(selected)) == {i for p in want for i in p}
        assert {p for p in map(frozenset, combinations(selected, 2)) if p in expanded} == want
        assert mirror._ReviewApart.for_group(mapped, dict.fromkeys(selected)) == want


def test_each_projected_pair_matches_the_uncompressed_record_and_payment_maps(monkeypatch):
    from random import Random

    rng = Random(842)
    for trial in range(54):
        ids = list(range(1, 15))
        rows = {i: {"id": i, "confirmed": rng.randrange(7) == 0, "shaped": rng.randrange(8) > 0} for i in ids}
        history = {}
        for _ in range(32):
            names = rng.sample([*ids, 17, 19], 8)
            if rng.randrange(3) == 0:
                _add(history, "separate", names[:4], names[4:])
            else:
                _add(history, "same", names[:1], names[1:2])
        ordered = list(history.items())
        if trial % 5 == 0:
            for _, item in ordered:
                item["seq"] //= 3
        rng.shuffle(ordered)
        kept = {} if trial % 7 == 0 else {i: rng.randrange(1, 6) for i in ids[5:] if rng.randrange(4)}
        _read_back(monkeypatch, dict(ordered), rows, kept)


def test_old_group_pairs_sharing_a_payment_keep_the_original_replay_order(monkeypatch):
    rows = {i: {"id": i, "confirmed": False, "shaped": True} for i in range(1, 9)}
    history = {}
    _add(history, "separate", [4], [2])
    _add(history, "separate", [1], [3])
    _add(history, "same", [1, 2], [3, 4])
    monkeypatch.setattr(mirror, "_precision", lambda *_: set())
    monkeypatch.setattr(mirror, "_group", lambda *_: {"pairs": [(1, 3), (2, 4)]})
    _read_back(monkeypatch, history, rows, {2: 1})
    # Although 2+4 was listed second in the group, 1+3 entered the fact
    # map second. It is the last surviving answer for this payment.
    assert mirror._rebuild_answers(1, mirror._Classes(1))[0] == {frozenset((1, 3)): ("same", "answer-2")}
    _add(history, "same", [2], [5])
    _add(history, "separate", [2], [5])
    _add(history, "same", [6], [7])
    _read_back(monkeypatch, history, rows, {2: 1, 6: 1, 7: 4})
