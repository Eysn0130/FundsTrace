"""Unrelated serial writes and real rejected ledger reads have different costs."""
from types import SimpleNamespace
import json

import pytest

from benchmarks.upgrade_open import Recorder


def test_repeated_read_after_an_edit_is_not_a_retry(tmp_path):
    log = Recorder(tmp_path / "aggregate.jsonl", None)
    current = object()

    def attempt(case, *, changed=False):
        nonlocal current
        before = ledger._written(case)
        if changed:
            current = object()
        return ledger._written(case) == before

    def read(case, *, moved=False, **kw):
        result = ledger._read_case(case, **kw)
        if moved:
            result = ledger._read_case(case)
        return result

    ledger = SimpleNamespace(_read=read, _read_case=attempt, _written=lambda case: current)
    try:
        log.watch_restarts(ledger)
        assert ledger._read(1)
        current = object()
        assert ledger._read(1)
        assert ledger._read(2)
        assert log.retries == 0
        assert not ledger._read(1, changed=True)
        assert ledger._read(1, moved=True)
        assert ledger._read(2)
        assert log.retries == 2
    finally:
        log.file.close()
    events = [json.loads(s) for s in (tmp_path / "aggregate.jsonl").read_text().splitlines()]
    assert [item["reason"] for item in events] == ["revision", "support"]
    assert all(set(item) == {"event", "reason", "cpu", "wall", "rss"} for item in events)


def test_older_programs_do_not_silently_claim_zero_retries(tmp_path):
    log = Recorder(tmp_path / "aggregate.jsonl", None)
    try:
        log.watch_restarts(SimpleNamespace(_read=lambda case: None))
        assert log.retries is None
    finally:
        log.file.close()


@pytest.mark.parametrize("failure", ["start", "skipped", "cancelled", "joined", "requeued"])
def test_request_clocks_belong_to_actual_queue_slots(failure, tmp_path, monkeypatch):
    from benchmarks import upgrade_open

    log = Recorder(tmp_path / "times", None)
    ledger = SimpleNamespace(_pending={}, _worker=None)

    def enqueue(cases, *, fail=False):
        if fail:
            raise RuntimeError("SYN no thread")
        ledger._pending.update(dict.fromkeys(cases))

    events = []
    fake = SimpleNamespace(t=1.)
    ledger._queue = enqueue
    log.write = lambda kind, **values: events.append((kind, values))
    try:
        monkeypatch.setattr(upgrade_open, "time", SimpleNamespace(perf_counter=lambda: fake.t))
        log.watch_queue(ledger)
        if failure == "start":
            with pytest.raises(RuntimeError, match="no thread"):
                ledger._queue([8], fail=True)
        elif failure == "cancelled":
            ledger._queue([8])
            ledger._pending.clear()
        elif failure == "skipped":
            ledger._queue([8])
            fake.t = 2.
            del ledger._pending[8]  # already read by the writer
        fake.t = 10.
        ledger._queue([8])
        if failure == "joined":
            fake.t = 10.75
            ledger._queue([8])
        assert list(ledger._pending.items()) == [(8, None)]
        fake.t = 11.
        del ledger._pending[8]
        if failure == "requeued":
            # Another write can reserve a slot before the old worker
            # reaches _read. Its timer must survive the old report.
            fake.t = 12.
            ledger._queue([8])
            fake.t = 14.
        log.report_start(8)
        assert events == [("queue", {"waited": 1., "retries": None})]
        if failure == "requeued":
            fake.t = 17.
            del ledger._pending[8]
            log.report_start(8)
            assert events[-1] == ("queue", {"waited": 5., "retries": None})
    finally:
        log.file.close()
    counters = log.queue_counts()
    assert counters["inserted"] == counters["removed"] + counters["cleared"]
    assert counters["cleared"] == int(failure == "cancelled")
    assert counters["joined"] == int(failure == "joined")
    assert counters["removed"] == 1 + int(failure in ("skipped", "requeued"))
    assert counters["waiting"] == 0
    assert counters["total_seconds"] == {"skipped": 2., "requeued": 6.}.get(failure, 1.)


def test_unknown_or_already_running_queue_stays_untouched(tmp_path):
    log = Recorder(tmp_path / "counts", None)
    try:
        for ledger in [SimpleNamespace(), SimpleNamespace(_pending={1: None}),
                       SimpleNamespace(_pending={}, _worker=object())]:
            pending = getattr(ledger, "_pending", None)
            log.watch_queue(ledger)
            assert getattr(ledger, "_pending", None) is pending
            assert log.queue_counts() is None
        log.report_start(1)
    finally:
        log.file.close()
    entry = json.loads((tmp_path / "counts").read_text())
    assert entry["event"] == "unmeasured_queue"
    assert set(entry) == {"event", "wall", "cpu", "rss"}
