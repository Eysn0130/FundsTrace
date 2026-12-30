"""A replaced decision and a projected exclusion have different witnesses."""
import pytest

from app import mirror_pairs as mirror
from test_mirror_history_admission import _add, _view


def _bounded(monkeypatch, answers, n):
    index = answers.history

    class Limit:
        probes = 0

        def __getattr__(self, name):
            return getattr(index, name)

        def excluded_at(self, a, b):
            self.probes += 1
            assert self.probes <= 8 * n, "examined the old answers pair by pair"
            return index.excluded_at(a, b)

    monkeypatch.setattr(answers, "history", Limit())


def _rows(n):
    return {i: {"id": i, "shaped": True, "confirmed": False} for i in range(1, 2 * n + 1)}


@pytest.mark.parametrize("last_corner", ["survives", "excluded", "reopened", "absent"])
def test_package_retains_a_partitioned_answer_exactly_while_some_pair_stands(monkeypatch, last_corner):
    n = 512
    a, b = list(range(1, n + 1)), list(range(n + 1, 2 * n + 1))
    history, rows = {}, _rows(n)
    _add(history, "separate", a, b)
    _add(history, "separate", b, a[:-1])
    _add(history, "separate", a[-1:], b[:-1])
    expected = {"answer-1", "answer-2"}
    if last_corner == "survives":
        expected.add("answer-0")
    elif last_corner == "absent":
        del rows[b[-1]]
    elif last_corner == "excluded":
        _add(history, "separate", a[-1:], b[-1:])
        expected.add("answer-3")
    else:
        _add(history, "same", b[-1:], a[-1:])
        _add(history, "same", a[-1:], [-1])
    _view(monkeypatch, history, rows)
    answers = mirror._answers(1)
    _bounded(monkeypatch, answers, n)
    monkeypatch.setattr(mirror, "_answers", lambda _: answers)
    assert mirror.valid_decision_ids(1) == sorted(expected)


def test_payment_exclusion_uses_the_latest_surviving_observation_pair(monkeypatch):
    n = 512
    a, b = list(range(1, n + 1)), list(range(n + 1, 2 * n + 1))
    history, rows = {}, _rows(n)
    _add(history, "separate", a, b)
    _add(history, "separate", b, a[:4])
    _add(history, "separate", [b[0]], [a[-1]])
    _add(history, "same", [a[-1]], [b[0]])
    _add(history, "same", [a[-1]], [-1])  # The joined pair was displaced.
    representatives = {**dict.fromkeys(a[1:], a[0]), **dict.fromkeys(b[1:], b[0])}
    monkeypatch.setattr(mirror, "same_side_representatives", lambda _: representatives)
    monkeypatch.setattr(mirror._Classes, "stable", lambda *_: {})
    _view(monkeypatch, history, rows)
    answers = mirror._answers(1)
    _bounded(monkeypatch, answers, n)
    payments, _, _ = mirror._payments(1, answers, mirror._Classes(1))
    assert payments.get(frozenset((a[0], b[0]))) == ("separate", "answer-1")
    assert payments.separate(b[-1], a[1])
    assert set(payments.all_members()) == set(rows)
