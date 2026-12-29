"""An in-flight progress read cannot earn a late import an on-time result."""
from types import SimpleNamespace

import pytest

from benchmarks import upgrade_open


@pytest.mark.parametrize(("completed", "late"), [(29.99, False), (30, False), (30.01, True)])
def test_last_poll_is_timed_when_the_receipt_arrives(monkeypatch, completed, late):
    elapsed = 0
    results = []

    def get(path):
        nonlocal elapsed
        elapsed = completed
        return response

    response = SimpleNamespace(raise_for_status=lambda: response, json=lambda: {
        "stage": "done", "mode": "synthetic", "mapping": {}, "import_id": "SYN-summary"})
    transport = SimpleNamespace(get=get, post=lambda *a, **kw: response)
    clock = SimpleNamespace(monotonic=lambda: elapsed, perf_counter=lambda: elapsed)
    recorder = SimpleNamespace(poll=lambda *args: None,
                               write=lambda name, **values: results.append((name, values)))
    monkeypatch.setattr(upgrade_open, "time", clock)
    result = upgrade_open._register(transport, 1, ("SYN.csv", b""), recorder)
    assert result == ("late" if late else None)
    assert results == [("receipt", {"observed": completed, "late": late})]


def test_wait_attribution_only_emits_a_known_label(monkeypatch):
    assert upgrade_open._operation() == "other"
    monkeypatch.setattr(upgrade_open, "_LOCK_SITES", {(__name__, "from_receipt"): "receipt_poll"})

    def from_receipt(synthetic_identifier):
        return upgrade_open._operation()

    assert from_receipt("SYN-case-ignored") == "receipt_poll"
