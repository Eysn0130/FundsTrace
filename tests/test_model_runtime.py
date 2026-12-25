"""The local model runtime starts, checks and ends its own processes. Synthetic only."""
from hashlib import sha256
import contextlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import textwrap
import threading
import time

import pytest

from app.services import model_runtime as mr
from app.services.decisions import calibration
from app.services.desktop_model_trial import ProviderError

STUB = Path(__file__).with_name("model_runtime_stub_server.py")
ROOT = Path(__file__).resolve().parents[1]
REAL_OWNER_CHECK = mr._default_owner_check()
# The stub needs only the standard library. A Windows venv python.exe is a
# redirector whose child would hold the port, so start the base interpreter.
STUB_PYTHON = getattr(sys, "_base_executable", None) or sys.executable


def _gone(pid, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if os.name == "nt":
            import ctypes
            kernel = ctypes.WinDLL("kernel32")
            kernel.OpenProcess.restype = ctypes.c_void_p
            handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
            if not handle:
                return True
            try:
                if kernel.WaitForSingleObject(ctypes.c_void_p(handle), 100) == 0:
                    return True
            finally:
                kernel.CloseHandle(ctypes.c_void_p(handle))
        else:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            time.sleep(0.05)
    return False


class Lab:
    """A runtime directory with the stub server, three synthetic weights and the embedding model's."""

    def __init__(self, root):
        self.root = root
        self.bin = root / "runtime"
        self.models = root / "models"
        self.bin.mkdir()
        self.models.mkdir()
        self.server = self.bin / "llama-server.py"
        shutil.copyfile(STUB, self.server)
        self.weights, files = {}, {}
        for index, role in enumerate((*mr.ROLES, mr.EMBED)):
            path = self.models / f"{role}.gguf"
            data = f"synthetic weight {role}".encode() * (index + 1)
            path.write_bytes(data)
            digest = sha256(data).hexdigest()
            self.weights[role] = {"path": str(path), "bytes": len(data), "sha256": digest}
            files[path.name] = {"sha256": digest, "bytes": len(data), "mtimeMs": path.stat().st_mtime_ns / 1e6}
        (self.models / "verified.json").write_text(json.dumps({"version": 1, "files": files}))
        self.runtimes = []

    def config(self, **change):
        return {"server": str(self.server), "lowMemory": False, "weights": self.weights, **change}

    def modes(self, **modes):
        (self.bin / "modes.json").write_text(json.dumps(modes))

    def runtime(self, owner_check=None, exclude_from_error_reporting=lambda name: True, total_memory=64 * 1024 ** 3,
                **change):
        # Stub servers leave the user's Error Reporting settings alone; one Windows test exercises the real exclusion.
        # The memory tier is stated here, never read from the machine that runs the tests: by default enough
        # for the three models together; the tests of the small tier ask for it.
        if owner_check is None:
            owner_check = REAL_OWNER_CHECK or (lambda port, pid: True)
        runtime = mr.ModelRuntime(self.config(**change), owner_check=owner_check, launcher=(STUB_PYTHON,),
                                  exclude_from_error_reporting=exclude_from_error_reporting, total_memory=total_memory)
        self.runtimes.append(runtime)
        return runtime

    def started(self, role=None):
        found = [json.loads(path.read_text()) for path in sorted(self.bin.glob("started-*.json"))]
        return [entry for entry in found if role is None or entry["argv"][entry["argv"].index("--alias") + 1] == role]

    def pids(self, runtime):
        return {role: process.popen.pid for role, process in runtime._processes.items()}


@pytest.fixture
def lab(tmp_path):
    value = Lab(tmp_path)
    yield value
    for runtime in value.runtimes:
        runtime.close()


def _view():
    return {"context": {"范围": "合成"}, "witnesses": {"W1": "合成原件"}, "question": "选一项",
            "choices": {"A": "动作甲", "DEFER": "待核"}}


def test_parameter_table_is_pinned():
    common, first = mr.PARAMETERS["common"], mr.PARAMETERS["first"]
    value = lambda args, name: args[args.index(name) + 1]
    assert value(common, "--host") == "127.0.0.1" and value(common, "--parallel") == "1"
    assert "--no-cache-prompt" in common and "--no-webui" in common and "--no-slots" in common
    # No prompt cache in host memory and nothing fitted to the memory found: the server's defaults are
    # 8192 MiB and "on". The context checkpoints stay at the default the model was measured with, written
    # out: at 0 the review model answers some prompts differently.
    assert value(common, "--cache-ram") == "0" and value(common, "--fit") == "off"
    assert value(common, "--ctx-checkpoints") == "32"
    assert "--offline" in common and value(common, "--gpu-layers") == "0"
    # Without it a usable GPU would still take host operations (--op-offload is on by default).
    assert value(common, "--device") == "none"
    # A first-answer batch below the context rejects wide tables on /v1/systemone.
    assert int(value(first, "--batch-size")) >= int(value(common, "--ctx-size")) == mr.CONTEXT
    assert int(value(first, "--ubatch-size")) >= mr.CONTEXT
    for forbidden in ("--hf-repo", "--model-url", "--tools", "--agent", "--props", "--metrics", "--api-key",
                      "--connect", "--rpc"):
        assert forbidden not in common + first + mr.PARAMETERS["recheck"]
    recheck = mr.PARAMETERS["recheck"]
    assert value(recheck, "--ctx-size") == "32768"
    # An answer written with another worker count can differ, so this one is a parameter like the others.
    assert recheck[:2] == ("--threads", "4") and "--threads" not in common + first
    assert tuple("8192" if arg == "32768" else arg for arg in recheck[2:]) == common


@pytest.mark.parametrize("change,reason", [
    ({"lowMemory": True}, "insufficient_memory"),
    ({"server": "/nonexistent/llama-server"}, "runtime_absent"),
])
def test_unavailable_settings_start_nothing(lab, change, reason):
    runtime = lab.runtime(**change)
    assert runtime.status()["reason"] == reason
    with pytest.raises(mr.Unavailable) as caught:
        with runtime.lease():
            pass
    assert caught.value.reason == reason
    assert lab.started() == []


@pytest.mark.parametrize("damage", ["missing", "size", "verified_hash", "mtime", "no_record"])
def test_unverified_weights_are_missing_models(lab, damage):
    path = Path(lab.weights["d3-nano"]["path"])
    record = json.loads((lab.models / "verified.json").read_text())
    if damage == "missing":
        path.unlink()
    elif damage == "size":
        path.write_bytes(path.read_bytes() + b"x")
    elif damage == "verified_hash":
        record["files"][path.name]["sha256"] = "0" * 64
    elif damage == "mtime":
        record["files"][path.name]["mtimeMs"] -= 10
    else:
        del record["files"][path.name]
    (lab.models / "verified.json").write_text(json.dumps(record))
    runtime = lab.runtime()
    assert runtime.status() == {"state": "unavailable", "reason": "models_missing",
                                "review": {"state": "unavailable", "reason": "models_missing"}}
    with pytest.raises(mr.Unavailable, match="models_missing"):
        with runtime.lease(mr.FIRST):
            pass
    assert lab.started() == []


def test_no_model_starts_when_crash_reports_cannot_be_kept_local(lab):
    asked = []
    runtime = mr.ModelRuntime(lab.config(), owner_check=REAL_OWNER_CHECK or (lambda port, pid: True),
                              launcher=(STUB_PYTHON,), exclude_from_error_reporting=lambda name: asked.append(name))
    lab.runtimes.append(runtime)
    assert asked == ["llama-server.py"]
    assert runtime.status()["reason"] == "runtime_failed"
    with pytest.raises(mr.Unavailable, match="runtime_failed"):
        with runtime.lease(("d1-2b",)):
            pass
    assert lab.started() == []


@pytest.mark.skipif(os.name != "nt", reason="Windows Error Reporting")
def test_windows_excludes_the_server_from_error_reporting_for_this_user(lab):
    import winreg

    path = r"Software\Microsoft\Windows\Windows Error Reporting\ExcludedApplications"
    try:
        runtime = lab.runtime(exclude_from_error_reporting=None)
        assert runtime.status()["state"] == "ready"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            value, kind = winreg.QueryValueEx(key, "llama-server.py")
        assert (value, kind) == (1, winreg.REG_DWORD)
    finally:
        with contextlib.suppress(FileNotFoundError), \
                winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, "llama-server.py")


def test_absent_runtime_and_platform_without_listener_check(lab, monkeypatch):
    class App:
        state = type("State", (), {})()

    assert mr.current(App).status()["reason"] == "runtime_absent"
    with pytest.raises(mr.Unavailable, match="runtime_absent"):
        with mr.current(App).lease():
            pass
    monkeypatch.setattr(mr, "_default_owner_check", lambda: None)
    runtime = mr.ModelRuntime(lab.config(), launcher=(STUB_PYTHON,))
    assert runtime.status()["reason"] == "runtime_absent"


@pytest.mark.parametrize("cores, expected", [(None, 1), (2, 2), (4, 4), (12, 4), (32, 4)])
def test_cpu_worker_budget_is_bound_to_the_runtime_receipt(lab, monkeypatch, cores, expected):
    monkeypatch.setattr(os, "cpu_count", lambda: cores)
    runtime = lab.runtime()
    try:
        assert runtime.facts()["threads"] == expected
    finally:
        runtime.close()


def test_first_answers_lease_starts_two_pinned_models_and_review_stays_closed(lab):
    runtime = lab.runtime()
    # The pinned release is a fact before any model has started.
    assert runtime.facts()["build"] == mr.BUILD and runtime.facts()["server_build"] == {}
    assert runtime.status() == {"state": "ready", "reason": None,
                                "review": {"state": "unavailable", "reason": "review_isolation_unavailable"}}
    assert lab.started() == []  # status never starts a process
    with runtime.lease(mr.FIRST) as provider:
        assert sorted(entry["argv"][3] for entry in lab.started()) == sorted(mr.FIRST)
        for role in mr.FIRST:
            (entry,) = lab.started(role)
            port = str(runtime._processes[role].port)
            assert entry["argv"] == ["--model", lab.weights[role]["path"], "--alias", role, "--port", port,
                                     "--threads", str(min(4, os.cpu_count() or 1)), *mr.PARAMETERS["common"],
                                     *mr.PARAMETERS["first"]]
        assert provider.business_decision("d1-2b", _view()) == {"choice": "A", "witness": "W1"}
        assert set(provider.first_transport) == {"d1-2b"}
        # No direct review path: the pending host refuses and the review model never loads.
        with pytest.raises(ProviderError):
            provider.review_counterparty("合成复审", (), None, lambda: None, None)
        assert provider.last_review_stage == "review_isolation_unavailable"
        assert lab.started(mr.RECHECK) == []
        # Membership questions never start a model.
        assert "d3-lite" not in provider.endpoints and mr.RECHECK in provider.endpoints
        with pytest.raises(TypeError):
            provider.endpoints.values()
        assert lab.started(mr.RECHECK) == []
        # Asking for the review model's endpoint loads it within the lease.
        provider.endpoints[mr.RECHECK]
        (entry,) = lab.started(mr.RECHECK)
        assert "--batch-size" not in entry["argv"]
        argv = entry["argv"]
        assert argv.count("--ctx-size") == 1
        assert argv[argv.index("--ctx-size") + 1] == "32768"
        assert mr.CONTEXT == 8192  # The two SystemOne inputs have not changed.
    with pytest.raises(ProviderError, match="lease ended"):
        provider.endpoints["d1-2b"]
    facts = runtime.facts()
    assert facts["weights"] == {role: lab.weights[role]["sha256"] for role in mr.ROLES}
    assert set(facts["server_build"]) == set(mr.ROLES) and facts["backend"] == "cpu"


@pytest.mark.parametrize("mode,owner", [
    ({"d1-2b": {"alias": "qwen35-9b"}}, None),
    ({"d1-2b": {"build": "b9999-other"}}, None),
    ({"d1-2b": {"slots": 4}}, None),
    ({}, lambda port, pid: False),
])
def test_unproven_server_is_killed(lab, mode, owner):
    lab.modes(**mode)
    runtime = lab.runtime(owner_check=owner)
    with pytest.raises(mr.Unavailable, match="runtime_failed"):
        with runtime.lease(("d1-2b",)):
            pass
    (entry,) = lab.started("d1-2b")
    assert runtime._processes == {}
    pid = int(next(lab.bin.glob("started-d1-2b-*.json")).stem.rsplit("-", 1)[1])
    assert _gone(pid)


def test_an_interrupted_check_never_leaves_an_unproven_model(lab):
    calls = []

    def check(port, pid):
        calls.append(pid)
        if len(calls) == 1:
            raise RuntimeError("synthetic interruption")
        return True

    runtime = lab.runtime(owner_check=check)
    with pytest.raises(RuntimeError):
        with runtime.lease(("d1-2b",)):
            pass
    assert runtime._processes == {} and _gone(calls[0])
    with runtime.lease(("d1-2b",)):
        assert calls[1] == runtime._processes["d1-2b"].popen.pid != calls[0]


def test_owner_check_sees_the_started_process(lab):
    seen = []
    runtime = lab.runtime(owner_check=lambda port, pid: seen.append((port, pid)) or True)
    with runtime.lease(("d3-nano",)):
        process = runtime._processes["d3-nano"]
        assert seen == [(process.port, process.popen.pid)]


@pytest.mark.skipif(REAL_OWNER_CHECK is None, reason="no listener table on this platform")
def test_platform_listener_check_rejects_other_owners(lab):
    runtime = lab.runtime()
    with runtime.lease(("d1-2b",)):
        process = runtime._processes["d1-2b"]
        assert REAL_OWNER_CHECK(process.port, process.popen.pid)
        assert not REAL_OWNER_CHECK(process.port, os.getpid())
        assert not REAL_OWNER_CHECK(mr._free_port(), process.popen.pid)


def test_dead_model_restarts_then_repeated_failure_sticks(lab):
    runtime = lab.runtime()
    with runtime.lease(("d1-2b",)):
        first = runtime._processes["d1-2b"].popen.pid
    runtime._processes["d1-2b"].popen.kill()
    runtime._processes["d1-2b"].popen.wait()
    with runtime.lease(("d1-2b",)):
        assert runtime._processes["d1-2b"].popen.pid != first
    lab.modes(**{"d3-nano": {"fail": True}})
    for _ in range(mr.MAX_FAILED_STARTS):
        with pytest.raises(mr.Unavailable, match="runtime_failed"):
            with runtime.lease(("d3-nano",)):
                pass
    assert runtime.status()["reason"] == "runtime_failed"
    with pytest.raises(mr.Unavailable, match="runtime_failed"):
        with runtime.lease(("d1-2b",)):
            pass


def test_slow_load_waits_and_load_limit_fails(lab, monkeypatch):
    lab.modes(**{"d1-2b": {"load_seconds": 1}})
    runtime = lab.runtime()
    with runtime.lease(("d1-2b",)) as provider:
        # The provider's clock starts after the load.
        assert provider.deadline - time.monotonic() > 59
    lab.modes(**{"d3-nano": {"load_seconds": 30}})
    monkeypatch.setattr(mr, "LOAD_SECONDS", 1)
    with pytest.raises(mr.Unavailable, match="runtime_failed"):
        with runtime.lease(("d3-nano",)):
            pass
    assert runtime.last_start_failure == "health"


def test_lazy_review_load_uses_the_thinking_grant_but_obeys_a_shorter_limit(lab, monkeypatch):
    from app.services import official_review_wire as wire

    runtime = lab.runtime()
    with runtime.lease(mr.FIRST) as provider:
        seen = []
        def endpoint(role, lease, deadline):
            assert role == mr.RECHECK and lease is runtime._lease
            seen.append(deadline)
        monkeypatch.setattr(runtime, "_endpoint", endpoint)
        monkeypatch.setattr(provider, "_review", lambda *a, **kw: provider.endpoints[mr.RECHECK])
        started = time.monotonic()
        provider.review_counterparty("SYN", {}, None, None, None, thinking=True)
        assert seen == [provider.deadline]
        assert started + wire.THINKING_SECONDS - 2 < seen[0] <= started + wire.THINKING_SECONDS
        provider.endpoints.deadline = started + 1
        provider.review_counterparty("SYN", {}, None, None, None, thinking=True)
        assert seen[1] == started + 1


def test_a_load_inside_a_lease_stops_at_the_provider_deadline(lab):
    lab.modes(**{mr.RECHECK: {"load_seconds": 30}})
    runtime = lab.runtime()
    for _ in range(mr.MAX_FAILED_STARTS + 1):
        with runtime.lease(mr.FIRST) as provider:
            provider.deadline = time.monotonic() + 0.5
            provider.endpoints.deadline = provider.deadline
            started = time.monotonic()
            with pytest.raises(ProviderError, match="deadline") as caught:
                provider.endpoints[mr.RECHECK]
            assert not isinstance(caught.value, mr.Unavailable) and time.monotonic() - started < 5
            assert mr.RECHECK not in runtime._processes
            provider.endpoints.deadline = time.monotonic() - 1
            before = len(lab.started(mr.RECHECK))
            with pytest.raises(ProviderError, match="deadline"):
                provider.endpoints[mr.RECHECK]
            assert len(lab.started(mr.RECHECK)) == before  # nothing starts once time is up
    # Running out of the caller's time is not a model failure.
    assert runtime.status()["state"] == "ready"


def test_review_deadline_also_bounds_waiting_for_a_foreground_load(lab):
    runtime = lab.runtime()
    errors = []
    with runtime.lease(mr.FIRST) as provider:
        def request_qwen():
            try:
                provider.endpoints[mr.RECHECK]
            except ProviderError as error:
                errors.append(error.args)

        # A cold foreground start owns this lock independently of the review.
        with runtime._start_lock:
            provider.deadline = time.monotonic() + 0.1
            caller = threading.Thread(target=request_qwen)
            caller.start()
            caller.join(1)
            stopped_in_time = not caller.is_alive()
        caller.join(5)
        assert stopped_in_time and errors == [("model deadline reached",)]
    assert lab.started(mr.RECHECK) == [] and runtime.last_start_failure is None


def test_expired_review_cannot_interrupt_a_ready_foreground_model(lab):
    runtime = lab.runtime()
    cuts = []
    runtime.on_front_yield(lambda: cuts.append("cut"))
    with runtime.front(5):
        with runtime.lease(mr.FIRST) as provider:
            provider.deadline = time.monotonic() - 1
            with pytest.raises(ProviderError, match="deadline"):
                provider.endpoints[mr.RECHECK]
            assert cuts == []


def test_revocation_while_loading_qwen_blocks_even_prompt_tokenization(lab, monkeypatch):
    import test_official_review_mcp as gate

    runtime = lab.runtime()
    active = True

    def fresh():
        if not active:
            raise ProviderError("synthetic source revoked")

    with gate._model([gate.says(gate.ANSWER)]) as (port, seen):
        def cold_load(role, deadline, *, lease=None):
            nonlocal active
            assert role == mr.RECHECK
            active = False
            return port

        monkeypatch.setattr(runtime, "_host", gate.Host(gate.Session.review, context_window=16384))
        with runtime.lease(mr.FIRST) as provider:
            monkeypatch.setattr(runtime, "_ensure", cold_load)
            with pytest.raises(ProviderError):
                provider.review_counterparty(gate.PROMPT, {}, None, fresh, gate.BINDING)
            assert not active and not seen.tokenized and not seen
            assert provider.official_review_receipt is None


def test_idle_models_unload_but_not_during_a_lease(lab, monkeypatch):
    monkeypatch.setattr(mr, "IDLE_SECONDS", 0.3)
    runtime = lab.runtime()
    with runtime.lease(("d1-2b",)):
        pid = runtime._processes["d1-2b"].popen.pid
        time.sleep(0.8)
        assert runtime._processes["d1-2b"].alive()
    assert _gone(pid, 5)
    assert runtime._processes == {}


def test_close_ends_models_and_fails_requests_in_flight(lab):
    lab.modes(**{"d3-nano": {"hang": True}})
    runtime = lab.runtime()
    outcome = []
    entered = threading.Event()

    def work():
        try:
            with runtime.lease(mr.FIRST) as provider:
                entered.set()
                provider.business_decision("d3-nano", _view())
        except Exception as error:
            outcome.append(error)
        else:
            outcome.append(None)

    thread = threading.Thread(target=work)
    thread.start()
    assert entered.wait(30)
    time.sleep(0.3)
    pids = list(lab.pids(runtime).values())
    started = time.monotonic()
    runtime.close()
    thread.join(10)
    assert not thread.is_alive() and time.monotonic() - started < 10
    assert isinstance(outcome[0], ProviderError)
    assert all(_gone(pid, 5) for pid in pids)
    assert runtime.status()["reason"] == "runtime_failed"
    with pytest.raises(mr.Unavailable, match="runtime_failed"):
        with runtime.lease(mr.FIRST):
            pass


def test_model_environment_is_an_allow_list(lab, monkeypatch):
    for name, value in {"LLAMA_ARG_PORT": "1", "HTTPS_PROXY": "http://127.0.0.1:9",
                        "http_proxy": "http://127.0.0.1:9", "FUND_DATA_DIR": str(lab.root)}.items():
        monkeypatch.setenv(name, value)
    runtime = lab.runtime()
    with runtime.lease(("d1-2b",)):
        pass
    (entry,) = lab.started("d1-2b")
    names = {name.upper() for name in entry["env"]}
    assert not {"LLAMA_ARG_PORT", "HTTPS_PROXY", "HTTP_PROXY", "FUND_DATA_DIR"} & names
    allowed = {"SYSTEMROOT", "WINDIR", "PATH"} if os.name == "nt" else {"PATH"}
    # The interpreter of the stub may add its own locale marker; nothing else is inherited.
    assert names - {"__CF_USER_TEXT_ENCODING", "LC_CTYPE"} <= allowed


def test_stub_runtime_serves_loopback_stubs(lab):
    runtime = lab.runtime()
    with runtime.lease(mr.ROLES):
        endpoints = {role: ("127.0.0.1", process.port) for role, process in runtime._processes.items()}
        stub = mr.StubRuntime(endpoints)
        assert stub.status()["state"] == "ready"
        with stub.lease(mr.FIRST) as provider:
            assert provider.business_decision("d3-nano", _view())["choice"] == "A"
            with pytest.raises(ProviderError):
                provider.review_counterparty("合成复审", (), None, lambda: None, None)
        assert stub.facts()["build"] == mr.BUILD
        stub.close()
        with pytest.raises(mr.Unavailable):
            with stub.lease():
                pass


@pytest.mark.skipif(os.name != "nt", reason="Windows job object")
def test_windows_models_end_with_a_killed_backend(lab):
    script = textwrap.dedent(f"""
        import json, sys, time
        from app.services import model_runtime as mr
        import os
        runtime = mr.ModelRuntime(json.loads(sys.argv[1]), launcher=(sys.argv[2],))
        with runtime.lease(("d1-2b",)):
            print(os.getpid(), runtime._processes["d1-2b"].popen.pid, flush=True)
            time.sleep(120)
    """)
    backend = subprocess.Popen([sys.executable, "-c", script, json.dumps(lab.config()), STUB_PYTHON], cwd=ROOT,
                               stdout=subprocess.PIPE, text=True)
    try:
        owner, model = map(int, backend.stdout.readline().split())
        assert not _gone(model, 0.5)
        # Kill the interpreter that built the job (not a venv redirector): no exit hook runs.
        import ctypes
        kernel = ctypes.WinDLL("kernel32")
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = kernel.OpenProcess(0x0001, False, owner)  # PROCESS_TERMINATE
        assert handle and kernel.TerminateProcess(ctypes.c_void_p(handle), 9)
        kernel.CloseHandle(ctypes.c_void_p(handle))
        assert _gone(owner, 10)
        assert _gone(model, 10)
    finally:
        backend.kill()
        backend.wait(10)


@pytest.mark.skipif(os.name != "nt", reason="Windows job object")
def test_windows_models_start_inside_the_backend_job(lab):
    import ctypes
    from ctypes import wintypes

    runtime = lab.runtime()
    with runtime.lease(("d1-2b",)):
        popen = runtime._processes["d1-2b"].popen
        inside = wintypes.BOOL()
        kernel = ctypes.WinDLL("kernel32")
        kernel.IsProcessInJob.argtypes = (wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL))
        assert kernel.IsProcessInJob(wintypes.HANDLE(int(popen._handle)), wintypes.HANDLE(mr._JOB),
                                     ctypes.byref(inside))
        assert inside.value


def test_every_lease_prepares_the_review_tree_before_its_provider_exists(lab, monkeypatch):
    calls = []

    class Host(mr._PendingReviewHost):
        def prepare(self):
            calls.append("prepare")

    made = mr._provider
    monkeypatch.setattr(mr, "_provider", lambda endpoints, host: calls.append("provider") or made(endpoints, host))
    runtime = mr.ModelRuntime(lab.config(), review_host=Host(), owner_check=REAL_OWNER_CHECK or (lambda port, pid: True),
                              launcher=(STUB_PYTHON,), exclude_from_error_reporting=lambda name: True)
    lab.runtimes.append(runtime)
    with runtime.lease(mr.FIRST):
        assert calls == ["prepare", "provider"]
    with runtime.lease(mr.FIRST):
        assert calls == ["prepare", "provider"] * 2
    # The stub reaches its endpoints only when asked a question.
    stub = mr.StubRuntime({role: ("127.0.0.1", 9) for role in mr.ROLES}, review_host=Host())
    with stub.lease(mr.FIRST):
        assert calls == ["prepare", "provider"] * 3
    stub.close()
    # A host without `prepare` (the pending host) has nothing to prepare.
    with runtime.lease(mr.FIRST):
        pass


@pytest.mark.parametrize("cpus,physical,platform,expected", [
    (16, 8, "win32", 8), (32, 16, "win32", 8), (12, 6, "win32", 5), (8, 4, "win32", 4), (16, 6, "win32", 5),
    (2, 1, "win32", 2), (16, None, "win32", 4), (16, 8, "darwin", 4),
])
def test_qwen_workers_follow_the_physical_cores(cpus, physical, platform, expected):
    assert mr._qwen_workers(cpus, platform, physical) == expected


def test_only_the_fastest_class_of_cores_is_counted():
    def core(speed):
        return (0).to_bytes(4, "little") + (48).to_bytes(4, "little") + bytes([1, speed]) + bytes(38)
    assert mr._fast_cores(core(0) * 8) == 8
    assert mr._fast_cores(core(1) * 6 + core(0) * 8) == 6
    assert mr._fast_cores(b"") is None and mr._fast_cores(bytes(48)) is None


def test_qwen_uses_its_own_frozen_worker_budget(lab, monkeypatch):
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    monkeypatch.setattr(mr, "_qwen_workers", lambda *_: 8)
    runtime = lab.runtime()
    monkeypatch.setattr(mr, "_qwen_workers", lambda *_: 4)
    with runtime.lease() as provider:
        provider.endpoints[mr.RECHECK]
        for role in mr.ROLES:
            [entry] = lab.started(role)
            argv = entry["argv"]
            # The review model reads with this processor's workers and writes with the same four everywhere.
            assert argv.count("--threads") == 1 and argv[argv.index("--threads") + 1] == "4"
            assert argv[argv.index("--threads-batch") + 1:][:1] == ["8"] if role == mr.RECHECK else "--threads-batch" not in argv
    assert runtime.facts()["threads"] == 4 and runtime.facts()["qwen_threads"] == 8


def test_the_processor_changes_no_revision(lab, monkeypatch):
    """The same models on a computer with other cores are the same calibrated configuration."""
    seen = set()
    for cpus, readers in ((2, 2), (8, 4), (12, 5), (20, 8)):
        monkeypatch.setattr(os, "cpu_count", lambda: cpus)
        monkeypatch.setattr(mr, "_qwen_workers", lambda *_: readers)
        runtime = lab.runtime()
        assert (runtime.facts()["threads"], runtime.facts()["qwen_threads"]) == (min(4, cpus), readers)
        seen.add(calibration.model_revision(runtime, "review-v1"))
        with runtime.lease((mr.RECHECK,)):
            pass
        runtime.close()
    assert len(seen) == 1
    assert {entry["argv"][entry["argv"].index("--threads") + 1] for entry in lab.started(mr.RECHECK)} == {"4"}
    # What does change an answer still is another configuration.
    monkeypatch.setattr(mr, "BUILD", "b12600")
    assert calibration.model_revision(lab.runtime(), "review-v1") not in seen


GIB = 1024 ** 3


SMALL = 16 * 1024 ** 3


def test_with_little_memory_the_review_model_replaces_the_first_answer_models(lab):
    runtime = lab.runtime(total_memory=SMALL)
    assert runtime.small_memory and not lab.runtime(total_memory=32 * 1024 ** 3).small_memory
    with runtime.lease(mr.FIRST) as provider:
        first = lab.pids(runtime)
        assert set(first) == set(mr.FIRST)
        provider.endpoints[mr.RECHECK]
        # The two first answers are in by the time the review is asked: their models go before Qwen loads.
        assert set(lab.pids(runtime)) == {mr.RECHECK}
        assert all(_gone(pid, 5) for pid in first.values())
    # The next item's first answers displace Qwen in turn.
    with runtime.lease(mr.FIRST):
        assert set(lab.pids(runtime)) == set(mr.FIRST)
    assert len(lab.started(mr.RECHECK)) == 1 and len(lab.started("d1-2b")) == 2


def test_with_enough_memory_the_three_models_stay_together(lab):
    runtime = lab.runtime()
    with runtime.lease(mr.FIRST) as provider:
        provider.endpoints[mr.RECHECK]
        assert set(lab.pids(runtime)) == set(mr.ROLES)


@pytest.mark.parametrize("total,split", [(16 * GIB, True), (24 * GIB - 1, True), (24 * GIB, False), (64 * GIB, False)])
def test_the_split_follows_physical_memory(lab, total, split):
    assert mr.ModelRuntime(lab.config(), owner_check=lambda port, pid: True, launcher=(STUB_PYTHON,),
                           exclude_from_error_reporting=lambda name: True, total_memory=total)._split is split


def test_this_machine_reports_its_physical_memory():
    assert mr._total_memory() > GIB


def test_with_little_memory_a_conversation_displaces_even_the_first_answers(lab):
    runtime = lab.runtime(total_memory=SMALL)
    with runtime.lease(mr.FIRST) as provider:
        with runtime.front(10):
            # The conversation has Qwen, and the first-answer models are gone.
            assert set(lab.pids(runtime)) == {mr.RECHECK} and provider.preempted
            with pytest.raises(ProviderError, match="lease ended"):
                provider.endpoints["d1-2b"]
    assert runtime.take_preempted()
    # A first-answer lease never takes the memory from a conversation in flight.
    with runtime.front(10):
        with pytest.raises(ProviderError, match="lease ended"):
            with runtime.lease(("d1-2b",)):
                pass
        assert set(lab.pids(runtime)) == {mr.RECHECK}


def test_a_large_write_cuts_background_work_but_not_a_conversation(lab, monkeypatch):
    monkeypatch.setattr(mr, "CHAT_GRACE_SECONDS", 0)
    runtime = lab.runtime()
    with runtime.lease(mr.FIRST) as provider:
        pids = lab.pids(runtime)
        # A background lease gives way at once: its requests are cut, its models stop, its item is asked again.
        started = time.monotonic()
        with runtime.hold_for_write() as held:
            assert held is True and runtime._processes == {} and provider.preempted
            assert all(_gone(pid, 5) for pid in pids.values())
            assert runtime.background_wait() == "write"
        assert time.monotonic() - started < 3 * mr.STOP_SECONDS
        assert runtime.take_preempted() and not runtime.take_preempted()
        with pytest.raises(ProviderError, match="lease ended"):
            provider.endpoints["d1-2b"]
    with runtime.front(10):
        # A conversation is never cut: the writer is told at once and writes in smaller parts.
        started = time.monotonic()
        with runtime.hold_for_write() as held:
            assert held is False and mr.RECHECK in runtime._processes
        assert time.monotonic() - started < 1
        assert runtime.background_wait() == "conversation"
    with runtime.hold_for_write() as held:
        assert held is True and runtime._processes == {}
        assert runtime.background_blocked()
        # Foreground requests are told to come back; a nested hold counts.
        for kind in mr.KINDS:
            with pytest.raises(mr.FrontBusy):
                with runtime.front(1, kind=kind):
                    pass
        with runtime.hold_for_write() as again:
            assert again is True
        assert runtime.background_blocked()
        # A lease waits for the write instead of starting a model under it.
        leased = threading.Event()

        def background():
            with runtime.lease(("d1-2b",)):
                leased.set()

        worker = threading.Thread(target=background)
        worker.start()
        assert not leased.wait(0.8) and runtime._processes == {}
        started = time.monotonic()
        with runtime.hold_for_write() as again:
            assert again is True and time.monotonic() - started < 1
        assert not leased.is_set()
    assert leased.wait(10)
    worker.join(10)
    assert not runtime.background_blocked() and runtime.background_wait() is None
    with runtime.front(10):
        pass


@pytest.mark.parametrize("stuck", [False, True])
def test_a_write_that_meets_a_conversation_holds_the_models_once_it_ends(lab, monkeypatch, stuck):
    monkeypatch.setattr(mr, "CHAT_GRACE_SECONDS", 1)
    monkeypatch.setattr(mr, "SWITCH_GRACE_SECONDS", 1)
    runtime = lab.runtime(total_memory=SMALL)
    leased = threading.Event()

    def background():
        with runtime.lease(("d1-2b",)):
            leased.set()

    worker = threading.Thread(target=background)
    talk = runtime.front(10)
    talk.__enter__()
    if stuck:  # The first attempt to stop the model fails: the write is still protected.
        process = runtime._processes[mr.RECHECK]
        stop = process.stop

        def failing():
            stop()
            raise OSError("synthetic")
        monkeypatch.setattr(process, "stop", failing)
    with runtime.hold_for_write() as held:
        assert held is False
        worker.start()
        # The conversation goes on, also with its next request; the background work waits.
        with runtime.front(10):
            assert not leased.wait(0.5) and mr.RECHECK in runtime._processes
        with pytest.raises(mr.FrontBusy):
            with runtime.front(1, kind="batch"):
                pass
        talk.__exit__(None, None, None)
        for _ in range(100):
            if not runtime._processes:
                break
            time.sleep(0.05)
        assert runtime._processes == {} and runtime.background_wait() == "write"
        assert not leased.wait(0.8)
    assert leased.wait(10)
    worker.join(10)
    assert (runtime._holds, runtime._writes) == (0, 0) and not runtime.background_blocked()


def test_a_hold_that_fails_halfway_does_not_refuse_the_models_for_good(lab, monkeypatch):
    runtime = lab.runtime()
    with runtime.lease(("d1-2b",)):
        pass
    [process] = runtime._processes.values()
    stop = process.stop

    def failing():
        stop()
        raise OSError("synthetic")

    monkeypatch.setattr(process, "stop", failing)
    with pytest.raises(OSError):
        with runtime.hold_for_write():
            pass
    assert runtime._holds == 0
    with runtime.lease(("d1-2b",)):
        pass


def test_a_write_never_waits_for_a_lease_thread_stuck_on_the_database(lab):
    # The lease's thread may be waiting for the very lock the writer holds: the writer must not wait for it.
    runtime = lab.runtime()
    inside, stuck = threading.Event(), threading.Event()

    def background():
        with runtime.lease(mr.FIRST):
            inside.set()
            stuck.wait(30)

    worker = threading.Thread(target=background, daemon=True)
    worker.start()
    assert inside.wait(10)
    started = time.monotonic()
    with runtime.hold_for_write() as held:
        assert held is True and time.monotonic() - started < 3 * mr.STOP_SECONDS
        assert worker.is_alive()
    stuck.set()
    worker.join(10)


def test_a_load_a_write_cuts_short_is_not_a_failed_start(lab):
    lab.modes(**{"d1-2b": {"load_seconds": 30}})
    runtime = lab.runtime()
    errors = []

    def background():
        try:
            with runtime.lease(("d1-2b",)):
                pass
        except ProviderError as error:
            errors.append(error.args)

    worker = threading.Thread(target=background)
    worker.start()
    for _ in range(200):
        if "d1-2b" in runtime._processes:
            break
        time.sleep(0.05)
    with runtime.hold_for_write() as held:
        assert held is True
        worker.join(10)
    assert errors == [("model lease ended",)]
    assert runtime._failed_starts == 0 and runtime.last_start_failure is None
    assert runtime.status()["state"] == "ready"


def test_a_runtime_without_models_holds_nothing_back():
    with mr.ABSENT.hold_for_write() as held:
        assert held is True
    assert not mr.ABSENT.background_blocked() and not mr.ABSENT.take_preempted()
    assert mr.ABSENT.background_wait() is None


def test_with_little_memory_the_receipt_facts_name_only_the_models_loaded_now(lab):
    """Nothing that reads the loaded models may expect the three together on a 16 GB machine."""
    runtime = lab.runtime(total_memory=SMALL)
    with runtime.lease(mr.FIRST) as provider:
        assert set(runtime.facts()["server_build"]) == set(mr.FIRST)
        provider.endpoints[mr.RECHECK]
        assert set(runtime.facts()["server_build"]) == {mr.RECHECK}
    # The weights and the pinned build, which bind a receipt, never depend on what is loaded.
    facts = runtime.facts()
    assert facts["weights"] == {role: lab.weights[role]["sha256"] for role in mr.ROLES} and facts["build"] == mr.BUILD


def test_a_mark_left_by_the_last_item_does_not_excuse_the_next_one(lab):
    runtime = lab.runtime()
    with runtime.lease(("qwen35-9b",)):
        # The conversation arrives after the item's last model call and before its lease ends.
        with runtime.front(10):
            pass
    # Nobody read the mark: the item had finished. The next lease starts clean.
    with runtime.lease(("d1-2b",)):
        assert not runtime.take_preempted()
    assert not runtime.take_preempted()


def test_with_little_memory_a_lease_that_gave_way_at_the_launcher_starts_nothing(lab):
    runtime = lab.runtime(total_memory=SMALL)
    entered, errors = threading.Event(), []

    def background():
        try:
            with runtime.lease(("d1-2b",)):
                entered.set()
        except ProviderError as error:
            errors.append(error.args)

    # The lease waits for the launcher while a conversation loads Qwen and takes the memory.
    with runtime._start_lock:
        worker = threading.Thread(target=background)
        worker.start()
        time.sleep(0.5)
        with runtime._state:
            runtime._front[(mr.RECHECK, "chat")] += 1
            runtime._preempted = runtime._lease
    worker.join(10)
    with runtime._state:
        runtime._front[(mr.RECHECK, "chat")] -= 1
    assert errors == [("model lease ended",)] and not entered.is_set() and lab.started("d1-2b") == []


def test_a_load_a_conversation_waits_for_is_not_stopped_by_a_write(lab, monkeypatch):
    # The conversation was told "loading" and will come back: its load counts as a conversation in use.
    monkeypatch.setattr(mr, "CHAT_GRACE_SECONDS", 0)
    lab.modes(**{mr.RECHECK: {"load_seconds": 2}})
    runtime = lab.runtime()
    with pytest.raises(mr.FrontLoading):
        with runtime.front(0.1):
            pass
    with runtime.hold_for_write() as held:
        assert held is False and runtime.background_wait() == "conversation" and runtime.background_blocked()
    for _ in range(100):
        if not runtime._front_loading:
            break
        time.sleep(0.05)
    with runtime.front(10):
        pass
    assert runtime._failed_starts == 0
    with runtime.hold_for_write() as held:
        assert held is True


def test_the_embedding_model_is_ready_on_its_own(lab):
    without = {role: weight for role, weight in lab.weights.items() if role != mr.EMBED}
    runtime = lab.runtime(weights=without)
    assert runtime.front_reason() is None
    assert runtime.front_reason("chat", mr.EMBED) == "models_missing"
    with pytest.raises(mr.Unavailable, match="models_missing"):
        with runtime.embed(10):
            pass
    # A damaged embedding weight holds back neither the review nor the conversation.
    Path(lab.weights[mr.EMBED]["path"]).write_bytes(b"damaged")
    runtime = lab.runtime()
    assert runtime.front_reason() is None and runtime.front_reason("batch", mr.EMBED) == "models_missing"
    with runtime.lease(mr.FIRST):
        pass
    with pytest.raises(ValueError):
        runtime.front_reason("chat", "d1-2b")


def test_the_embedding_model_starts_with_its_own_parameters_and_stays_out_of_receipts(lab):
    runtime = lab.runtime()
    with runtime.embed(10) as port:
        assert isinstance(port, int) and set(lab.pids(runtime)) == {mr.EMBED}
    [entry] = lab.started(mr.EMBED)
    argv = entry["argv"]
    assert argv[argv.index("--model") + 1] == lab.weights[mr.EMBED]["path"]
    assert argv[argv.index("--threads") + 1] == str(min(4, os.cpu_count() or 1))
    assert argv[argv.index("--pooling") + 1] == "last" and "--embedding" in argv
    assert argv[argv.index("--ubatch-size") + 1] == "2048" and argv[argv.index("--ctx-size") + 1] == str(mr.CONTEXT)
    assert mr.EMBED not in runtime.facts()["weights"] and mr.EMBED not in mr.PARAMETERS
    # With enough memory it sits beside a lease's models.
    with runtime.lease(mr.FIRST) as provider:
        provider.endpoints[mr.RECHECK]
        with runtime.embed(10):
            assert set(lab.pids(runtime)) == {*mr.ROLES, mr.EMBED} and not provider.preempted


def test_with_little_memory_a_knowledge_search_takes_the_first_answers_memory_but_not_qwen(lab, monkeypatch):
    monkeypatch.setattr(mr, "CHAT_GRACE_SECONDS", 0)
    runtime = lab.runtime(total_memory=SMALL)
    with runtime.lease(mr.FIRST) as provider:
        first = lab.pids(runtime)
        with runtime.embed(10):
            assert set(lab.pids(runtime)) == {mr.EMBED} and provider.preempted
            assert all(_gone(pid, 5) for pid in first.values())
            assert runtime.background_blocked()
            with pytest.raises(ProviderError, match="lease ended"):
                provider.endpoints["d1-2b"]
    assert runtime.take_preempted() and not runtime.background_blocked()
    # A lease that has reached its review shares Qwen's memory group with the embedding model.
    with runtime.lease(mr.FIRST) as provider:
        provider.endpoints[mr.RECHECK]
        with runtime.embed(10):
            assert set(lab.pids(runtime)) == {mr.RECHECK, mr.EMBED} and not provider.preempted
    # A first-answer lease never takes the memory from a search in flight.
    with runtime.embed(10):
        with pytest.raises(ProviderError, match="lease ended"):
            with runtime.lease(("d1-2b",)):
                pass


def test_batch_embedding_is_the_lowest_tier(lab, monkeypatch):
    monkeypatch.setattr(mr, "CHAT_GRACE_SECONDS", 0)
    runtime = lab.runtime()
    cuts = []
    runtime.on_front_yield(lambda: cuts.append("embed"), kind="batch", role=mr.EMBED)
    runtime.on_front_yield(lambda: cuts.append("qwen"), kind="batch")
    with runtime.embed(10, kind="batch"):
        with runtime.embed(10):
            # A search cuts indexing in flight, never Qwen's batch work.
            assert cuts == ["embed"]
            with pytest.raises(mr.FrontBusy):
                with runtime.embed(1, kind="batch"):
                    pass
    with runtime.lease(mr.FIRST):
        with pytest.raises(mr.FrontBusy):
            with runtime.embed(1, kind="batch"):
                pass
    with runtime.front(10):
        with pytest.raises(mr.FrontBusy):
            with runtime.embed(1, kind="batch"):
                pass
    with runtime.hold_for_write() as held:
        assert held
        for kind in mr.KINDS:
            with pytest.raises(mr.FrontBusy):
                with runtime.embed(1, kind=kind):
                    pass


def test_with_little_memory_a_search_keeps_the_background_waiting_for_the_grace(lab, monkeypatch):
    monkeypatch.setattr(mr, "CHAT_GRACE_SECONDS", 30)
    small = lab.runtime(total_memory=SMALL)
    with small.embed(10):
        pass
    assert small.background_blocked() and small.background_wait() == "conversation"
    # With enough memory a search displaces nothing, so it holds nothing back.
    large = lab.runtime()
    with large.embed(10):
        pass
    assert not large.background_blocked() and large.background_wait() is None


def test_a_review_does_not_take_qwen_between_two_steps_of_a_conversation(lab, monkeypatch):
    monkeypatch.setattr(mr, "CHAT_GRACE_SECONDS", 30)
    runtime = lab.runtime()
    with runtime.lease() as provider:
        with runtime.front(10):
            pass
        with pytest.raises(ProviderError, match="lease ended"):
            provider.endpoints[mr.RECHECK]
    assert runtime.take_preempted()


def test_with_little_memory_batch_work_on_a_model_stopped_for_the_other_group_is_cut_first(lab):
    runtime = lab.runtime(total_memory=SMALL)
    cuts = []
    runtime.on_front_yield(lambda: cuts.append((mr.RECHECK, len(runtime._processes))), kind="batch")
    runtime.on_front_yield(lambda: cuts.append((mr.EMBED, len(runtime._processes))), kind="batch", role=mr.EMBED)
    with runtime.front(10, kind="batch"):
        pass
    with runtime.embed(10, kind="batch"):
        pass
    assert set(lab.pids(runtime)) == {mr.RECHECK, mr.EMBED} and cuts == []
    with runtime.lease(mr.FIRST):
        assert set(lab.pids(runtime)) == set(mr.FIRST)
    # Both were marked as cut while their processes were still up, before either was stopped.
    assert sorted(cuts) == [(mr.EMBED, 2), (mr.RECHECK, 2)]


def test_an_idle_embedding_model_unloads(lab, monkeypatch):
    monkeypatch.setattr(mr, "IDLE_SECONDS", 0.3)
    runtime = lab.runtime()
    with runtime.embed(10):
        pid = lab.pids(runtime)[mr.EMBED]
        time.sleep(0.8)
        assert runtime._processes[mr.EMBED].alive()
    assert _gone(pid, 5)
    assert runtime._processes == {}


def test_a_large_write_stops_batch_embedding_and_refuses_searches_until_it_ends(lab):
    runtime = lab.runtime()
    cuts = []
    runtime.on_front_yield(lambda: cuts.append("cut"), kind="batch", role=mr.EMBED)
    with runtime.embed(10, kind="batch"):
        pid = lab.pids(runtime)[mr.EMBED]
        with runtime.hold_for_write() as held:
            # Indexing gives way like other background work: its request is cut and the model stops.
            assert held is True and cuts == ["cut"] and runtime._processes == {}
            assert _gone(pid, 5)
            for kind in mr.KINDS:
                with pytest.raises(mr.FrontBusy):
                    with runtime.embed(1, kind=kind):
                        pass
    with runtime.embed(10) as port:
        assert isinstance(port, int) and set(lab.pids(runtime)) == {mr.EMBED}
