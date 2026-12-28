"""Several cases of a question set beside each other (`scripts/decision_set_workers.py`). Synthetic only."""
import json
from multiprocessing import Pipe
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from app.services import model_runtime as mr
from app.services.desktop_model_trial import ProviderError
from test_model_runtime import lab  # noqa: F401 - the stand-in servers

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import decision_set_run as runner  # noqa: E402
import decision_set_workers as workers  # noqa: E402


@pytest.fixture
def lent(lab):  # noqa: F811
    """(the starting process's runtime, a function that makes a worker's runtime, the pipes)."""
    runtime, pipes = lab.runtime(), []
    models = workers.Models(runtime)

    def worker():
        (near, far), (known, asked) = Pipe(), Pipe()
        models.attach(near, known)
        pipes.append((far, asked))
        made = workers.shared(lab.config(), far, asked)
        made._server, made._contained, made._owner_check = lab.server, True, lambda *_: True
        lab.runtimes.append(made)
        return made
    yield runtime, worker, pipes
    for pair in pipes:
        for pipe in pair:
            pipe.close()


def test_two_workers_ask_the_same_servers_one_after_the_other(lab, lent):  # noqa: F811
    runtime, worker, _ = lent
    one, two = worker(), worker()
    order, entered, leave = [], threading.Event(), threading.Event()

    def first():
        with one.lease() as provider:
            order.append(("one", {role: provider.endpoints[role] for role in mr.ROLES}))
            entered.set()
            leave.wait(20)
            order.append(("one ends", None))

    def second():
        entered.wait(20)
        with two.lease() as provider:
            order.append(("two", {role: provider.endpoints[role] for role in mr.ROLES}))
    threads = [threading.Thread(target=run) for run in (first, second)]
    for thread in threads:
        thread.start()
    entered.wait(20)
    # What the runtime is can be asked while another worker holds the models.
    assert two.facts() == runtime.facts() and two._reason() is None
    time.sleep(0.5)
    leave.set()
    for thread in threads:
        thread.join(20)
    assert [name for name, _ in order] == ["one", "one ends", "two"] and order[0][1] == order[2][1]
    assert len(lab.started()) == 3 and not one._processes and not two._processes
    assert len(runtime._processes) == 3
    # As the runtime itself gives them: an address the program can connect to.
    assert order[0][1] == {role: ("127.0.0.1", process.port) for role, process in runtime._processes.items()}


def test_a_worker_keeps_no_model_after_its_lease_and_starts_none(lab, lent):  # noqa: F811
    _, worker, _ = lent
    one = worker()
    with one.lease((mr.ROLES[0],)) as provider:
        token = one._lease
        assert len(lab.started()) == 1
        assert provider.endpoints[mr.ROLES[1]] and len(lab.started()) == 2  # loaded when it is asked for
    with pytest.raises(ProviderError, match="lease ended"):
        one._ensure(mr.ROLES[0], lease=token)
    with pytest.raises(ProviderError, match="lease ended"):
        one._ensure(mr.EMBED)
    with pytest.raises(mr._StartFailed):
        one._start(mr.ROLES[0])
    one._select_device()
    assert one._idle is None and one._device is None
    with one.lease((mr.ROLES[0],)):  # and the next lease is served as before
        assert len(lab.started()) == 2


def test_the_first_request_of_a_lease_builds_on_nothing_another_worker_left(lab, lent, monkeypatch):  # noqa: F811
    runtime, worker, _ = lent
    one, two = worker(), worker()
    endpoint, scope = runtime._endpoint, mr.inference_slot.Scope()

    def keyed(role, lease, limit):
        port = endpoint(role, lease, limit)
        if role == mr.RECHECK and runtime._processes[role].slot is None:
            runtime._processes[role].slot = mr.inference_slot.Slot()
        return port
    monkeypatch.setattr(runtime, "_endpoint", keyed)

    def turns(made):
        found = []
        with made.lease((mr.RECHECK,)) as provider:
            for _ in range(2):
                port = provider.endpoints[mr.RECHECK][1]
                slot = provider.endpoints.inference_slot(port)
                with slot.turn(scope, 1) as turn:
                    found.append(turn.reuse)
                    turn.complete = True
        return found, slot.headers()
    # Within a lease as in the product; over a lease's end never.
    assert turns(one) == turns(two) == turns(one) == ([False, True], runtime._processes[mr.RECHECK].slot.headers())


def test_a_refusal_reaches_the_worker_as_the_runtime_gave_it(lab, lent, monkeypatch):  # noqa: F811
    runtime, worker, pipes = lent
    one = worker()

    def differs(role, port, lease):
        runtime._was_preempted = True
        raise ProviderError("model lease ended")
    with monkeypatch.context() as patched:
        patched.setattr(runtime, "_check_answers", differs)
        with pytest.raises(ProviderError, match="model lease ended"):
            with one.lease():
                pass
    assert one.take_preempted() is True and one.take_preempted() is False
    with one.lease((mr.ROLES[0],)) as provider, monkeypatch.context() as patched:
        patched.setattr(runtime, "_endpoint", lambda *_: (_ for _ in ()).throw(ProviderError("model deadline reached")))
        with pytest.raises(ProviderError) as ended:
            provider.endpoints[mr.ROLES[1]]
    assert ended.value.args == ("model deadline reached",) and one.take_preempted() is False
    runtime._low_memory = True
    assert one.status()["reason"] == "insufficient_memory"
    with pytest.raises(mr.Unavailable) as refused:
        with one.lease():
            pass
    assert refused.value.reason == "insufficient_memory"


def test_a_worker_that_is_gone_frees_the_models(lab, lent):  # noqa: F811
    _, worker, pipes = lent
    one, two = worker(), worker()
    pipes[0][0].send(("lease", (mr.ROLES[0],)))
    assert pipes[0][0].recv() == ("ok", None)
    pipes[0][0].close()
    with two.lease((mr.ROLES[0],)) as provider:
        assert provider.endpoints[mr.ROLES[0]]


@pytest.fixture
def run(tmp_path):
    """Write a set of the given cases, and start the runner on it with two workers."""
    (tmp_path / "runtime.json").write_text(json.dumps({"weights": {"d3": {"sha256": "1"}}}))

    def made(*names):
        for name in names:
            (tmp_path / "set/cases" / name).mkdir(parents=True)
        (tmp_path / "set/questions.jsonl").write_text("".join(json.dumps({"id": name}) + "\n" for name in names))

    def start(*more, wait=True):
        process = subprocess.Popen([sys.executable, str(ROOT / "tests/decision_set_workers_stub.py"), "number", "--set", str(tmp_path / "set"),
                                    "--out", str(tmp_path / "out"), "--runtime", str(tmp_path / "runtime.json"), "--workers", "2", *more],
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return process.communicate(timeout=120)[0] if wait else process
    start.set, start.lines, start.folder = made, lambda name: runner._lines(tmp_path / "out" / f"{name}.jsonl"), tmp_path
    return start


def test_two_workers_answer_every_case_once_and_under_its_own_id(run):
    names = [f"c{number}" for number in range(7)] + ["bad"]
    run.set(*names)
    said = run()
    assert "END; 1 of this range not answered" in said, said
    answers = run.lines("answers")
    assert sorted(entry["id"] for entry in answers) == names[:-1] and all(entry["joined"] == [entry["id"]] for entry in answers)
    assert [entry["id"] for entry in run.lines("failed")] == ["bad"]
    assert [entry["id"] for entry in run.lines("reviewed")] == [entry["id"] for entry in answers]
    wrong = runner.uncountable(run.folder / "out")
    assert set(wrong) == {"not_held_out"}  # the stand-in run is no sealed one; nothing else speaks against it
    # One worker goes on with the same folder: only the failed case is run again.
    assert "7 already answered" in run("--workers", "1") and [entry["id"] for entry in run.lines("failed")] == ["bad", "bad"]


def test_a_hard_stop_in_the_middle_leaves_whole_cases_and_the_next_start_goes_on(run):
    run.set("a", "slow1", "slow2", "b", "c")
    process, begun = run(wait=False), lambda: list(run.folder.glob("set/cases/slow*/begun-*"))
    try:
        deadline = time.monotonic() + 60
        while (len(begun()) < 2 or not run.lines("answers")) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert len(begun()) == 2
        # Both workers are in a case; the starting process is killed.
        process.kill()
        process.wait(20)
    finally:
        process.kill()
    assert [entry["id"] for entry in run.lines("answers")] == ["a"]
    (run.folder / "set/go").touch()
    # The workers it left behind write nothing: only the starting process holds the files.
    time.sleep(1)
    assert [entry["id"] for entry in run.lines("answers")] == ["a"]
    assert "END; 0 of this range not answered" in run()
    assert sorted(entry["id"] for entry in run.lines("answers")) == ["a", "b", "c", "slow1", "slow2"]
    assert set(runner.uncountable(run.folder / "out")) == {"not_held_out"}


def test_a_worker_that_ends_in_a_case_stops_the_run(run):
    run.set("a", "dies", "b", "c", "d")
    said = run()
    assert workers.LEFT in said and "END;" not in said
    assert "dies" not in {entry["id"] for entry in run.lines("answers")}


def _swapped(cases, leases, info):
    cases.send(("next", None))
    cases.recv()
    cases.send(("case", {"id": "a", "entries": [("answers.jsonl", {"id": "b"})], "stop": None}))
    cases.recv()


def _unready(cases, leases, info):
    cases.send(("ended", "not ready"))


@pytest.mark.parametrize("target,why", [(_swapped, "another case"), (_unready, "not ready")])
def test_an_answer_under_another_id_is_never_written_and_no_case_begins_before_all_are_ready(lab, target, why):  # noqa: F811
    written = []
    assert why in workers.beside(1, target, (), [(1, {"id": "a"})], written.append, lab.runtime())
    assert not written


def _plain(folder, cases, leases, info):
    cases.send(("next", None))
    while (given := cases.recv()) is not None:
        position, question = given
        with open(os.path.join(folder, "log"), "a") as log:
            log.write(f"begins {question['id']}\n")
        time.sleep(0.2)
        with open(os.path.join(folder, "log"), "a") as log:
            log.write(f"ends {question['id']}\n")
        cases.send(("case", {"id": question["id"], "entries": [], "stop": None}))
        cases.send(("next", None))
    cases.send(("ended", None))


@pytest.mark.parametrize("left", [[0], [workers.ROOM]], ids=["short", "enough"])
def test_where_memory_is_short_a_case_waits_for_the_one_beside_it(lab, tmp_path, monkeypatch, left):  # noqa: F811
    # Short: there is room for a case only while no other is in hand.
    begun, done = [], []
    monkeypatch.setattr(workers, "room", lambda: left[0] or (0 if len(begun) > len(done) else workers.ROOM))

    def jobs():
        for at in range(6):
            begun.append(at)
            yield at, {"id": str(at)}
    assert workers.beside(2, _plain, (str(tmp_path),), jobs(), lambda found: done.append(found["id"]), lab.runtime()) is None
    assert sorted(done) == [str(at) for at in range(6)]
    kinds = [line.split()[0] for line in (tmp_path / "log").read_text().splitlines()]
    assert (kinds == ["begins", "ends"] * 6) == (left[0] == 0)


def test_no_case_begins_where_waiting_for_memory_does_not_help(lab, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(workers, "room", lambda: 0)
    monkeypatch.setattr(workers, "PATIENCE", 0)
    assert workers.beside(2, _plain, (str(tmp_path),), [(1, {"id": "a"})], lambda _: None, lab.runtime()) == workers.NO_ROOM
    assert not (tmp_path / "log").exists()


def test_the_settings_of_a_run_hold_for_one_worker_and_for_several():
    assert runner._setting({"kind": "number", "workers": 4, "range": [1, 2]}) == runner._setting({"kind": "number"})
    assert os.path.basename(runner.__file__) == "decision_set_run.py"
