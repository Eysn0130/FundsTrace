"""An old group-wide answer need not be tested again for every new pair."""
from datetime import datetime, timedelta
from random import Random

import pytest

from app import mirror_pairs as mirror, native
from test_mirror_history_admission import _add, _view


def _rows(ids):
    return [{"id": i, "trade_time": datetime(2041, 2, 1), "trade_time_utc": None} for i in ids]


@pytest.mark.parametrize("entry", ["money", "answered", "matching"])
def test_one_reopened_choice_needs_no_dense_pair_scan(monkeypatch, entry):
    n = 1024
    payers = _rows(range(1, n + 1))
    payees = _rows(range(n + 1, n * 2 + 1))
    rows = {r["id"]: r for r in payers + payees}
    history = {}
    _add(history, "separate", range(1, n + 1), range(n + 1, n * 2 + 1))
    _add(history, "same", [2 * n], [n])
    _add(history, "same", [n], [2 * n + 1])
    _view(monkeypatch, history, rows)
    projection = mirror._selected_apart(1, list(rows.values()))
    probes = 0
    lookup = mirror._ReviewApart.__contains__

    def counted(self, pair):
        nonlocal probes
        probes += 1
        assert probes <= 8 * n, "walked the old exclusion pair by pair"
        return lookup(self, pair)

    monkeypatch.setattr(mirror._ReviewApart, "__contains__", counted)
    if entry == "money":
        assert mirror._open_pairs(payers, payees, projection, set()) == [(n, 2 * n)]
    elif entry == "answered":
        assert not mirror._judged_apart(payers, payees, set(), projection)
    else:
        assert mirror._matching(payers, payees, set(), mirror._Rules((), projection)) == {n: 2 * n}


def test_sparse_choices_keep_the_same_search_order(monkeypatch):
    rng = Random(338)
    a, b = list(range(1, 35)), list(range(51, 87))
    for step in range(24):
        rng.shuffle(a)
        rng.shuffle(b)
        history = {}
        _add(history, "separate", a[:17], b)
        other = b[1:] if step % 3 == 0 else b
        _add(history, "separate", other, a[17:])
        apart = {frozenset((i, j)) for i in a for j in (b if i in a[:17] else other)}
        for k in range(180):
            i, j = rng.choice(a), rng.choice(b)
            if k % 3:
                i, j = j, i
            if k % 7:
                _add(history, "same", [i], [j])
                apart.discard(frozenset((i, j)))
            else:
                _add(history, "separate", [i], [j])
                apart.add(frozenset((i, j)))
        payers, payees = _rows(a), _rows(b)
        rows = {r["id"]: r for r in payers + payees}
        dated = set(rng.sample(list(rows), 16))
        for row in rows.values():
            row["trade_time"] += timedelta(days=rng.randrange(23), hours=rng.randrange(4))
        tables = [{i: {key: {rng.randrange(3)} for key in rng.sample((1, 2, 3), rng.randrange(4))}
                   for i in rows if rng.randrange(3)} for _ in range(step % 4)]
        _view(monkeypatch, history, rows)
        actual = mirror._selected_apart(1, list(rows.values()))
        assert isinstance(actual, mirror._ReviewApart)
        assert (actual.reopened(payers, payees) is None) == (step % 3 == 0)
        assert mirror._matching(payers, payees, dated, mirror._Rules(tables, actual)) == (
            mirror._matching(payers, payees, dated, mirror._Rules(tables, apart)))
        assert mirror._judged_apart(payers, payees, dated, actual) == (
            mirror._judged_apart(payers, payees, dated, apart))
        assert mirror._open_pairs(payers, payees, actual, dated) == mirror._open_pairs(payers, payees, apart, dated)


def test_large_prefix_follows_the_day_index_even_when_ids_disagree(monkeypatch):
    payers, payees = _rows(range(74, 0, -1)), _rows(range(150, 76, -1))
    rows = {r["id"]: r for r in payers + payees}
    history = {}
    _add(history, "separate", range(1, 75), range(77, 151))
    for r in payees:
        r["trade_time"] -= timedelta(days=r["id"] % 3)
    apart = set()
    for i in range(1, 75):
        for j in range(77, 151):
            if i > 69 or j > 145:
                apart.add(frozenset((i, j)))
            else:
                _add(history, "same", [j], [i])
    _view(monkeypatch, history, rows)
    actual = mirror._selected_apart(1, list(rows.values()))
    assert isinstance(actual, mirror._ReviewApart)
    if native.core:
        assert isinstance(actual.history, native.core.PairHistory)
    expected = mirror._open_pairs(payers, payees, apart, set())
    assert len(expected) == mirror.OPEN_PAIR_LIMIT + 1
    assert mirror._open_pairs(payers, payees, actual, set()) == expected
