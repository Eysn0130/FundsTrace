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


def test_unidentified_or_mixed_builds_do_not_qualify():
    from benchmarks.runner import CorrectnessError
    current = {"sources": "a"*64}
    identity = SimpleNamespace(load=lambda: current, build_manifest=lambda: current)
    assert upgrade_open._program(identity) == current["sources"]
    for stamp in (None, {}, {"sources": "b"*64}, {"sources": "z"*64}):
        identity.load = lambda: stamp
        with pytest.raises(CorrectnessError):
            upgrade_open._program(identity)


def test_representatives_cannot_trade_equal_amounts_or_form_a_cycle():
    from benchmarks.runner import CorrectnessError

    def rows(first, second):
        return [{"id": n, "source_row": pos, "amount": 2, "kept": rep}
                for n, pos, rep in [(1, 2, first), (2, 46, first), (3, 3, second), (4, 47, second)]]

    upgrade_open._ownership(rows(1, 4), {1, 4})
    with pytest.raises(CorrectnessError, match="another posting"):
        upgrade_open._ownership(rows(4, 1), {1, 4})
    crossed = rows(1, 4)
    crossed[0]["kept"] = 2
    with pytest.raises(CorrectnessError, match="not its own"):
        upgrade_open._ownership(crossed, {1, 2, 4})


@pytest.mark.parametrize("count", [44, 88])
def test_first_totals_follow_the_published_count(count):
    from benchmarks.runner import CorrectnessError
    spec = {"background": 0, "variant": "short"}
    amounts = [{"currency": "CNY", "amount": "12813.00" if count == 44 else "25626.00"}]
    summary = {"flows": count, "amount_totals": amounts,
               "funds": {"count": {"lower": 0, "upper": count}, "observation_count": 88, "confirmed_event_count": 0}}
    assert upgrade_open._first_totals(spec, summary)["observations"] == 88
    with pytest.raises(CorrectnessError, match="first exposure"):
        upgrade_open._first_totals(spec, {**summary, "funds": {**summary["funds"], "confirmed_event_count": 44}})
    with pytest.raises(CorrectnessError, match="first total"):
        upgrade_open._first_totals(spec, {**summary, "amount_totals": [{**amounts[0], "currency": "USD"}]})
    with pytest.raises(CorrectnessError, match="publication"):
        upgrade_open._first_totals(spec, {**summary, "flows": 87})


def test_recovery_cannot_rewrite_a_saved_receipt_or_restart_the_attempt():
    from benchmarks.runner import CorrectnessError
    before = dict(case_id=1, import_id="SYN", attempt=1, result_json="{}")
    reports = []
    log = SimpleNamespace(write=lambda event, count: reports.append((event, count)))

    def recovery(rows):
        reads = iter(([before], rows))
        imports = SimpleNamespace(recover_interrupted=lambda: {"resumed": 0})
        upgrade_open._watch_receipts(imports, lambda *args: next(reads), log)
        return imports.recover_interrupted()

    assert recovery([before]) == {"resumed": 0}
    for changed in ([], [before, before], [{**before, "attempt": 2}], [{**before, "result_json": "{ }"}]):
        with pytest.raises(CorrectnessError, match="Committed receipt"):
            recovery(changed)
    assert reports == [("recovered_reports", 1)]


def test_unsettled_amounts_must_signal_the_duplicate_exposure():
    from benchmarks.runner import CorrectnessError
    spec = {"background": 0, "variant": "short"}
    summary = {"flows": 88, "amount_totals": [{"currency": "CNY", "amount": "25626.00"}],
               "funds": {"count": {"lower": 0, "upper": 88}, "observation_count": 88, "confirmed_event_count": 0},
               "ledgers_unread": None}
    with pytest.raises(CorrectnessError, match="Unexplained"):
        upgrade_open._first_totals(spec, summary)
    assert upgrade_open._first_totals(spec, {**summary, "ledgers_unread": "pending"})["questions"] == 0
    summary["undecided_groups"] = [{"currency": "CNY", "count": 44}]
    assert upgrade_open._first_totals(spec, summary)["questions"] == 44
