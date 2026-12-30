"""Pair review must replay outside decisions without re-reading the entire case."""
from random import Random

from app import mirror_pairs as mirror, native
from test_mirror_pair_pages import synthetic_group


def test_only_loaded_ids_are_needed_to_show_a_pair(client, database, make_case, monkeypatch):
    # Eight payers and eight payees in the same time window, one answered
    # pair, mixed clocks and several unrelated records on the same account.
    case = int(synthetic_group(database, make_case, 0))
    group, = database.q_raw("""select group_key from mirror_groups where case_id=?
             order by group_key limit 1""", [case])
    url = f"/api/v1/cases/{case}/mirror-groups/{group['group_key']}/pairs"
    checked, membership = [], []
    present, members = mirror._present, mirror._member_rows

    def wide(cid, ids):
        checked.append((int(cid), set(ids)))
        return present(cid, ids)

    def selected(cid, ids):
        membership.append((int(cid), set(ids)))
        return members(cid, ids)

    monkeypatch.setattr(mirror, "_present", wide)
    monkeypatch.setattr(mirror, "_member_rows", selected)
    original = native.core
    with monkeypatch.context() as reader:
        reader.setattr(native, "core", None)
        expected = client.get(url, params={"limit": 64}).raise_for_status().json()
        assert expected["total"] > 1
        assert any(row["judged"] == "separate" for row in expected["items"])
        assert len(checked) == len(membership) == 1
        assert checked[0][0] == membership[0][0] == case
        assert checked[0][1] < membership[0][1]
    checked.clear()
    membership.clear()
    indexed = []
    if original:
        build = original.PairHistory

        def observe(events):
            indexed.append(len(events))
            return build(events)

        monkeypatch.setattr(original, "PairHistory", observe)
    got = client.get(url, params={"limit": 64}).raise_for_status().json()
    assert got == expected
    assert len(membership) == 1
    assert len(checked) == int(original is None)
    assert bool(indexed) is bool(original)


def _add(history, verdict, left, right):
    index = len(history)
    history[index] = {"seq": index, "verdict": verdict,
                      "sides": {**dict.fromkeys(left, "payer"), **dict.fromkeys(right, "payee")}}


def test_every_pair_and_every_affected_member_match_the_full_decision_history(monkeypatch):
    from itertools import combinations

    rng = Random(381)
    rows = {i: {"shaped": True, "id": i} for i in range(1, 107)}
    monkeypatch.setattr(mirror, "_present", lambda _, ids: {k: rows[k] for k in ids if k in rows})
    history = {}
    monkeypatch.setattr(mirror, "_decisions", lambda _: history)
    _add(history, "separate", [1, 2], [4, 5])
    _add(history, "same", [1], [4])
    _add(history, "same", [1], [107])  # Later withdrawn. No older answer may return.
    _add(history, "same", [5], [1])
    _add(history, "same", [4], [2])

    def compare(included):
        facts, _, _ = mirror._standing(1)
        expected = {pair for pair, (tag, _) in facts.items() if pair <= included.keys() and tag == "separate"}
        members = {i for pair in expected for i in pair}
        projection = mirror._review_history(1, included)
        got = mirror._ReviewApart.for_group(projection, included)
        assert mirror._Rules((), got).members == members
        assert {pair for pair in map(frozenset, combinations(included, 2)) if pair in got} == expected
        return got

    assert mirror._Rules((), compare(rows)).members == {2, 5}
    assert compare({i: rows[i] for i in [1, 2, 4]}) == frozenset()
    for _ in range(36):
        for _ in range(12):
            sample = rng.sample(range(1, 112), 12)
            if rng.randrange(3):
                _add(history, rng.choice(["same", "separate"]), sample[:1], sample[1:2])
            else:
                _add(history, "separate", sample[:6], sample[6:])
        compare({i: rows[i] for i in rng.sample(list(rows), rng.choice([5, 64, 65, 94]))})


def test_old_whole_answers_require_the_outside_rows_and_clocks(monkeypatch):
    records = {i: {"id": i, "shaped": True} for i in range(1, 6)}
    history = {}
    _add(history, "separate", [1], [2])
    _add(history, "same", [4, 1], [5, 2])
    monkeypatch.setattr(mirror, "_decisions", lambda _: history)
    monkeypatch.setattr(mirror, "_present", lambda _, ids: {k: records[k] for k in ids if k in records})
    calls = []

    def precision(_, rows):
        calls.append([r["id"] for r in rows])
        return {4}

    def grouped(a, b, dated):
        assert dated == {4}
        assert [r["id"] for r in a + b] == [1, 4, 2, 5]
        return {"pairs": [(2, 1), (4, 5)]}

    monkeypatch.setattr(mirror, "_precision", precision)
    monkeypatch.setattr(mirror, "_group", grouped)

    def result():
        group = {key: records[key] for key in (1, 2)}
        return mirror._ReviewApart.for_group(mirror._review_history(1, group), group)

    assert result() == frozenset()
    assert calls == [[1, 4, 2, 5]]
    records[4]["shaped"] = False
    assert result() == frozenset([frozenset([1, 2])])
    del records[4]
    assert result() == frozenset([frozenset([1, 2])])
    assert len(calls) == 1


def test_large_negative_keeps_both_sides_and_exact_exceptions(monkeypatch):
    size = 4096
    rows = dict.fromkeys(range(2 * size), {})
    history = {}
    _add(history, "separate", range(size), range(size, size * 2))
    _add(history, "same", [size], [0])
    _add(history, "same", [0], [2 * size + 1])
    _add(history, "same", [size - 1], [size])
    _add(history, "separate", [size], [size - 1])

    def expanded(*args):
        raise AssertionError("no expansion of the two full sides")

    monkeypatch.setattr(mirror, "_decisions", lambda _: history)
    monkeypatch.setattr(mirror, "_present", lambda *_: rows)
    monkeypatch.setattr(mirror, "pair_facts", expanded)
    index = mirror._review_history(1, rows)
    group = mirror._ReviewApart.for_group(index, rows)
    assert group.members == rows.keys()
    assert frozenset([0, size]) not in group
    assert frozenset([0, 1]) not in group
    assert frozenset([size - 1, size]) in group
    assert frozenset([size - 1, 2 * size - 1]) in group
    assert not mirror._ReviewApart.for_group(index, {key: rows[key] for key in (size, 0)})


def test_matching_order_and_every_page_follow_the_exact_separations(monkeypatch):
    from datetime import datetime, timedelta
    from decimal import Decimal
    from types import SimpleNamespace

    width = 44
    left = list(range(1, width + 1))
    right = list(range(width + 1, 2 * width + 1))
    sides = {**dict.fromkeys(left, "payer"), **dict.fromkeys(right, "payee")}
    rows = {}
    for i in sides:
        at = datetime(2026, 2, 3, 12) + timedelta(seconds=i % 3)
        rows[i] = {"id": i, "amount": Decimal("12.37"), "currency": "CNY", "shaped": True,
                   "payer_account": "SYN-A", "payee_account": "SYN-B", "trade_time": at,
                   "trade_time_utc": None, "basis": "unqualified", "trade_no": "", "summary": "",
                   "self_account": "SYN-A" if i in left else "SYN-B"}
    history = {}
    _add(history, "separate", left, right)
    # Leave two choices per payer and one completely unrestricted pair
    # of endpoints. The matching seeds its search with those endpoints.
    for i, payer in enumerate(left):
        for j, payee in enumerate(right):
            if not i or not j or j in (i, (i + 1) % width):
                _add(history, "same", [payer], [payee])
    _add(history, "separate", [right[-1]], [left[-1]])
    _add(history, "same", [left[-2]], [2 * width + 1])
    monkeypatch.setattr(mirror, "_precision", lambda *_: {left[2], right[2]})
    monkeypatch.setattr(mirror, "_decisions", lambda _: history)
    monkeypatch.setattr(mirror, "_present", lambda *_: rows)

    def group(decisions):
        read = SimpleNamespace(history=decisions, rows={i: dict(row) for i, row in rows.items()},
                               references={}, keys={i: (-i,) for i in rows})
        return mirror._GroupPairs(1, sides, read=read)

    all_facts = mirror.pair_facts(1, history, rows)
    expected = group(frozenset(pair for pair, (verdict, _) in all_facts.items() if verdict == "separate"))
    current = group(mirror._review_history(1, rows))
    assert current.apart.members == rows.keys() - {left[0], right[0]}
    assert current.suggested() == expected.suggested()
    assert current.suggested()
    for anchor in (None, left[-1], right[2], 999):
        for offset in range(0, width * width + 31, 31):
            page = current.page(anchor, offset, 31)
            assert page[0] == width * width
            assert page == expected.page(anchor, offset, 31)
