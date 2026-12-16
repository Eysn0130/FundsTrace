"""The shipped llama.cpp server, started by the model runtime on Windows (model-runtime-windows.yml).

Runs only where the workflow staged the pinned server (scripts/llama_runtime.py stage) and fetched a tiny public
GGUF: FUNDS_TRACE_LLAMA_DIR and FUNDS_TRACE_TINY_GGUF. The weight is a public toy model, not one of the product's
three; no case data. The backend's frozen parent sets its own DLL directory, which a child inherits, so the test
does the same with a folder holding an older Visual C++ runtime and checks every module the server loaded.
"""
import ctypes
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.request

import pytest

from app.services import model_runtime as mr

LLAMA = os.environ.get("FUNDS_TRACE_LLAMA_DIR")
GGUF = os.environ.get("FUNDS_TRACE_TINY_GGUF")
# The Windows model runtime workflow sets FUNDS_TRACE_REQUIRE_REAL_LLAMA, so there a missing server fails instead of skipping.
if os.environ.get("FUNDS_TRACE_REQUIRE_REAL_LLAMA") == "1" and (os.name != "nt" or not LLAMA or not GGUF):
    raise RuntimeError("The real llama.cpp server test is required here but its server or GGUF is missing")
pytestmark = pytest.mark.skipif(os.name != "nt" or not LLAMA or not GGUF,
                                reason="needs the staged Windows llama.cpp server and a tiny GGUF")
RUNTIME_DLLS = {"msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll", "libomp.dll"}


def _modules(pid):
    script = f"(Get-Process -Id {pid}).Modules | ForEach-Object {{ $_.FileName }}"
    output = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
                            check=True, capture_output=True, encoding="utf-8").stdout
    return [Path(line.strip()) for line in output.splitlines() if line.strip()]


def _inside(path, folder):
    return os.path.normcase(str(path.resolve())).startswith(os.path.normcase(str(Path(folder).resolve())) + os.sep)


def _weights(tmp_path):
    # Weights in a folder with Chinese characters and a space, as in a user's profile.
    models = tmp_path / "模型 目录"
    models.mkdir()
    data = Path(GGUF).read_bytes()
    digest = sha256(data).hexdigest()
    weights, files = {}, {}
    for role in mr.ROLES:
        path = models / f"{role}.gguf"
        path.write_bytes(data)
        weights[role] = {"path": str(path), "bytes": len(data), "sha256": digest}
        files[path.name] = {"sha256": digest, "bytes": len(data), "mtimeMs": path.stat().st_mtime_ns / 1e6}
    (models / "verified.json").write_text(json.dumps({"version": 1, "files": files}))
    return weights


def test_the_shipped_server_answers_and_loads_only_its_own_runtime(tmp_path):
    weights = _weights(tmp_path)
    server = Path(LLAMA) / "funds-trace-llama-server.exe"

    # Like PyInstaller's bootloader for the frozen backend: a DLL directory holding an older Visual C++ runtime.
    older = Path(sys.base_prefix)
    assert (older / "vcruntime140.dll").is_file()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.SetDllDirectoryW.argtypes = [ctypes.c_wchar_p]
    assert kernel.SetDllDirectoryW(str(older))
    try:
        runtime = mr.ModelRuntime({"server": str(server), "lowMemory": False, "weights": weights},
                                  total_memory=64 * 1024 ** 3)
        try:
            assert runtime.status()["state"] == "ready"
            with runtime.lease(("d1-2b",)) as provider:
                host, port = provider.endpoints["d1-2b"]
                body = json.dumps({"prompt": "Once upon a time", "n_predict": 4, "temperature": 0}).encode()
                request = urllib.request.Request(f"http://{host}:{port}/completion", data=body,
                                                 headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(request, timeout=60) as response:
                    assert response.status == 200 and json.loads(response.read())["content"] is not None
                modules = _modules(runtime._processes["d1-2b"].popen.pid)
            names = {path.name.lower(): path for path in modules}
            assert RUNTIME_DLLS <= names.keys()
            system = os.environ["SystemRoot"]
            for path in modules:
                ours = path.name.lower() in RUNTIME_DLLS or path.name.lower().startswith(("llama", "ggml", "mtmd", "funds-trace-"))
                assert _inside(path, LLAMA) if ours else _inside(path, system), f"{path} loaded from outside"
        finally:
            runtime.close()
    finally:
        kernel.SetDllDirectoryW(None)
    print(json.dumps({"modules": sorted(str(path) for path in modules)}, ensure_ascii=False, indent=1))


def test_the_shipped_server_frees_its_slot_when_a_conversation_cuts_a_review_turn(tmp_path):
    # A review turn in flight on Qwen, cut when the foreground agent asks through app.services.agent_model:
    # the review's request ends without an answer, and the server's single slot serves the conversation at once.
    from http.client import HTTPConnection
    from threading import Event, Thread
    from types import SimpleNamespace
    import time

    from app.services import agent_model
    from app.services.desktop_model_trial import ProviderError

    weights = _weights(tmp_path)
    # The memory tier is stated: the three models may stay together, so only the slot is at stake here.
    runtime = mr.ModelRuntime({"server": str(Path(LLAMA) / "funds-trace-llama-server.exe"), "lowMemory": False,
                               "weights": weights}, total_memory=64 * 1024 ** 3)
    app = SimpleNamespace(state=SimpleNamespace(model_runtime=runtime))
    leased, ended, release, seen = Event(), Event(), Event(), {}

    def review():
        with runtime.lease(("qwen35-9b",)) as provider:
            leased.set()
            started = time.perf_counter()
            seen["turns"] = 0
            # The toy model may finish a turn in a second or two: keep the review at work until it is cut,
            # in flight (the transport fails) or between two turns (the lease has ended).
            while time.perf_counter() - started < 90:
                try:
                    provider._request("qwen35-9b", "/completion", {
                        "prompt": "Once upon a time", "n_predict": 7000, "ignore_eos": True, "temperature": 0})
                    seen["turns"] += 1
                except ProviderError as error:
                    seen["review"] = error.args[0]
                    break
            seen["review_s"] = round(time.perf_counter() - started, 3)
            seen["preempted"] = provider.preempted
            ended.set()
            release.wait(120)

    worker = Thread(target=review, daemon=True)
    try:
        described = agent_model.describe(app)
        assert described["available"]
        worker.start()
        assert leased.wait(120)
        time.sleep(2)  # the review is generating
        assert not ended.is_set()
        started = time.perf_counter()
        connection = HTTPConnection("127.0.0.1", app.state.agent_model.port, timeout=120)
        body = {"model": described["model"], "stream": False, "max_tokens": 4, "temperature": 0,
                "messages": [{"role": "user", "content": "Once upon a time"}]}
        connection.request("POST", "/v1/chat/completions", body=json.dumps(body), headers={
            "Authorization": f"Bearer {described['apiKey']}", "Content-Type": "application/json"})
        response = connection.getresponse()
        answer = json.loads(response.read())
        served = time.perf_counter() - started
        assert ended.wait(30)
        print(json.dumps({"conversation_served_s": round(served, 3), **seen}))
        assert response.status == 200 and answer["choices"][0]["message"] is not None
        # The review was cut, in a turn or between two, not left to run on, and the lease knows why.
        assert seen["review"] in ("model transport or response failed", "model lease ended") and seen["preempted"] is True
        assert served < 20
        assert runtime.take_preempted() and runtime.background_blocked()
    finally:
        release.set()
        worker.join(30)
        agent_model.close(app)
        runtime.close()
