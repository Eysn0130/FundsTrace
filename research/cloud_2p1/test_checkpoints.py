"""Only validated, contiguous measurements of this interrupted run are reusable."""
import json
import subprocess

import pytest

from .checkpoints import Continuation, parent


def make(folder, n):
    path = folder/f"verify-{n:08d}"
    path.mkdir()
    return path


def producer(name, folder):
    item = {"stage": name, "amount": "0.01"}
    (folder/(name.replace(" ", "-")+".json")).write_text(json.dumps(item))
    return item


def forbidden(*_):
    raise AssertionError("completed stage was repeated")


def first(tmp_path, target=None):
    a = make(tmp_path, 1)
    state = Continuation(a, None, {"code": "a"}, target)
    state.measure("report", producer)
    return a, state


def test_resumption_preserves_original_and_rechecks_all_stages_after_the_gap(tmp_path):
    old, state = first(tmp_path)
    state.measure("open_readers issuer", producer)
    state.measure("open_readers window", producer)
    # Simulate the crash between producing output and recording completion.
    (old/"open_readers-issuer.done").unlink()
    original = {p.name: p.read_bytes() for p in old.iterdir()}
    log = []
    def again(name, folder):
        log.append(name)
        return producer(name, folder)
    current = make(tmp_path, 2)
    resumed = Continuation(current, old.name, {"code": "a"}, None)
    assert resumed.measure("report", forbidden)["amount"] == "0.01"
    for group in ("issuer", "window"):
        resumed.measure("open_readers "+group, again)
    assert log == ["open_readers issuer", "open_readers window"]
    assert original == {p.name: p.read_bytes() for p in old.iterdir()}
    restarted = Continuation(make(tmp_path, 3), current.name, {"code": "a"}, None)
    assert restarted.measure("report", forbidden)["stage"] == "report"
    assert restarted.measure("open_readers issuer", forbidden)["stage"] == "open_readers issuer"


def test_a_failed_child_with_valid_looking_output_has_no_replay_credit(tmp_path):
    def fail(name, folder):
        producer(name, folder)
        raise subprocess.CalledProcessError(1, ["synthetic"])
    old, state = first(tmp_path)
    with pytest.raises(subprocess.CalledProcessError):
        state.measure("live", fail)
    assert not (old/"live.done").exists()
    new = Continuation(make(tmp_path, 2), old.name, {"code": "a"}, None)
    new.measure("report", forbidden)
    assert new.measure("live", producer)["amount"] == "0.01"


@pytest.mark.parametrize("change", ["source", "mode", "target", "completed", "receipt", "mix", "order", "link"])
def test_resume_cannot_substitute_another_source_or_result(tmp_path, change):
    old, state = first(tmp_path, b"original")
    state.measure("cold", producer)
    if change == "completed":
        (old/"evidence.json").write_text("{}")
    elif change == "receipt":
        (old/"report.json").write_text('{"amount":"1.00"}')
    elif change == "mix":
        other = make(tmp_path, 3)
        Continuation(other, None, {"code": "a"}, b"original").measure("report", producer)
        (old/"report.done").write_bytes((other/"report.done").read_bytes())
    elif change == "link":
        (old/"report.json").rename(old/"copy.json")
        (old/"report.json").symlink_to(old/"copy.json")
    target = None if change == "mode" else b"another" if change == "target" else b"original"
    with pytest.raises(ValueError):
        resumed = Continuation(make(tmp_path, 2), old.name, {"code": "b" if change == "source" else "a"}, target)
        resumed.measure("cold" if change == "order" else "report", forbidden)


@pytest.mark.parametrize("bad", ["..", "verify-12345678/..", "/etc", "verify-001", "verify-12345678.json"])
def test_only_private_run_names_are_accepted(tmp_path, bad):
    with pytest.raises(ValueError):
        parent(tmp_path, bad)
