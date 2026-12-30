"""Standing decisions constrain both displayed money and model admission."""
from random import Random

import pytest

from app import funds_projection, mirror_pairs as mirror, native, same_side_pairs


def _add(history, verdict, left, right, actor="user"):
    seq = len(history)
    history[f"answer-{seq}"] = {"seq": seq, "actor": actor, "verdict": verdict,
                                "sides": {**dict.fromkeys(left, "payer"), **dict.fromkeys(right, "payee")}}


def _view(monkeypatch, history, rows):
    monkeypatch.setattr(mirror, "_decisions", lambda _, absent=False: history)
    monkeypatch.setattr(mirror, "_present", lambda _, ids: {i: rows[i] for i in ids if i in rows})


@pytest.fixture
def wide_answer(monkeypatch):
    # This one negative describes 16,777,216 pairs. Do not construct
    # that product even when a later exception was itself displaced.
    n = 4096
    history = {}
    _add(history, "separate", range(1, n + 1), range(n + 1, 2 * n + 1))
    _add(history, "same", [1], [n + 1])
    _add(history, "same", [1], [-1])  # Withdrawn counterpart.
    _add(history, "same", [2], [n + 2])
    _add(history, "separate", [n + 2], [2])
    _add(history, "same", [3], [n + 3])
    _add(history, "same", [n + 4], [4], actor="model")
    rows = {i: {"shaped": True, "confirmed": False, "id": i} for i in range(1, 2 * n + 1)}
    _view(monkeypatch, history, rows)

    def expanded(*_):
        raise AssertionError("attempted full pair expansion")

    monkeypatch.setattr(mirror, "pair_facts", expanded)
    return n


def test_model_respects_the_last_user_partner_even_when_withdrawn(wide_answer):
    n = wide_answer
    assert mirror._user_paired(1, {1})
    assert not mirror._user_paired(1, {n + 1, 2, n + 2, 4})
    assert mirror._user_paired(1, {n + 3, n + 4})


def test_current_readings_use_only_surviving_affirmatives(wide_answer):
    n = wide_answer
    assert mirror._same_answers(1) == {(3, n + 3): "answer-5", (n + 4, 4): "answer-6"}
    assert mirror._same_answers(1, people_only=True) == {(3, n + 3): "answer-5"}


@pytest.mark.parametrize("entry", ["canvas", "amount"])
def test_pending_and_amount_use_exactly_the_unanswered_pair(monkeypatch, wide_answer, entry):
    n = wide_answer
    rows = [{"id": i, "flow_id": i, "shown": True, "side": "payer" if i <= n else "payee",
             "group_key": "synthetic", "score_same": 0, "facts_json": "{}", "oversize": True}
            for i in (1, 2, n + 1, n + 2)]
    monkeypatch.setattr(mirror, "_precision", lambda *_: set())
    monkeypatch.setattr(mirror, "_adjacent", lambda *_: True)
    if entry == "canvas":
        monkeypatch.setattr(mirror.db, "q_raw", lambda *_: rows)
        group, = mirror.pending_on_canvas(1, 1)
        assert group["open_pairs"] == [["1", str(n + 1)]]
        assert group["member_ids"] == [str(r["id"]) for r in rows]
    else:
        monkeypatch.setattr(funds_projection, "_selected_mirror_members", lambda *_: rows)
        monkeypatch.setattr(same_side_pairs, "undecided_groups", lambda *_: [])
        selections = [[(1,), (n + 1,)], [(1, n + 1)], [(2,), (n + 2,)], [(n + 1,), (2,)],
                      [(1, 2), (n + 1, n + 2)], [(1,)], []]
        assert funds_projection.undecided_among(1, selections) == [1, 0, 0, 0, 1, 0, 0]


def test_every_surviving_pair_and_actor_match_exhaustive_replay(monkeypatch):
    rng = Random(2231)
    history = {}
    ids = [*range(1, 28), -8, -9, -(1 << 63), (1 << 63) - 1]
    rows = {i: {"id": i, "shaped": i % 7 != 0, "confirmed": i % 11 == 0}
            for i in ids if i > 0}
    _view(monkeypatch, history, rows)
    built = []
    if native.core:
        constructor = native.core.PairHistory

        def observe(events):
            built.append(len(events))
            return constructor(events)

        monkeypatch.setattr(native.core, "PairHistory", observe)
    _add(history, "same", [1], [2])
    _add(history, "same", [3], [2], actor="model")
    _add(history, "separate", [2], [3])
    assert not mirror._same_answers(1, people_only=True)
    # The user's answer is still protected against new machine rulings.
    assert mirror._user_paired(1, {1})
    for _ in range(30):
        for _ in range(8):
            values = rng.sample(ids, 12)
            actor = rng.choice(("user", "user", "model"))
            if rng.randrange(3) != 0:
                _add(history, "same", values[:1], values[1:2], actor)
            else:
                _add(history, "separate", values[:6], values[6:])
        shuffled = list(history.items())
        rng.shuffle(shuffled)
        unordered = dict(shuffled)
        _view(monkeypatch, unordered, rows)
        expected = mirror.pair_facts(1, history, rows)
        all_same = {p: key for p, (tag, key) in expected.items() if tag == "same"}
        assert mirror._affirmatives(1, unordered)[0] == all_same
        for people in (False, True):
            active = {}
            for p, key in all_same.items():
                if not p <= rows.keys() or people and history[key]["actor"] == "model":
                    continue
                if any(rows[i]["confirmed"] or not rows[i]["shaped"] for i in p):
                    continue
                active[tuple(sorted(p, key=lambda i: history[key]["sides"][i] != "payer"))] = key
            assert mirror._same_answers(1, people_only=people) == active
        users = {k: d for k, d in history.items() if d["actor"] == "user"}
        protected = {i for p, (t, _) in mirror.pair_facts(1, users, rows).items() if t == "same" for i in p}
        assert {i for i in ids if mirror._user_paired(1, {i})} == protected
    assert bool(built) == bool(native.core)


def test_old_aggregate_answer_needs_all_competitors_but_protects_absent_members(monkeypatch):
    history = {}
    _add(history, "same", [2, 1], [4, 3])
    _add(history, "same", [1], [5])
    _add(history, "separate", [5], [1])
    rows = {i: {"id": i, "shaped": True, "confirmed": False} for i in range(1, 6)}
    _view(monkeypatch, history, rows)
    monkeypatch.setattr(mirror, "_precision", lambda _, group: {group[-1]["id"]})

    def matched(payers, payees, dates):
        assert dates == {4}
        assert [r["id"] for r in payers + payees] == [1, 2, 3, 4]
        return {"pairs": [(4, 1), (3, 2)]}

    monkeypatch.setattr(mirror, "_group", matched)
    assert mirror._same_answers(1) == {(2, 3): "answer-0"}
    assert {i for i in rows if mirror._user_paired(1, {i})} == {2, 3}
    rows[4]["shaped"] = False
    assert not mirror._same_answers(1)
    assert not mirror._user_paired(1, {1, 2, 3, 4, 5})
    del rows[4]
    assert not mirror._same_answers(1)
    assert {i for i in range(1, 6) if mirror._user_paired(1, {i})} == {1, 2, 3, 4}
