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
        runtime = mr.ModelRuntime({"server": str(server), "lowMemory": False, "weights": weights})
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


def test_the_shipped_server_stops_a_foreground_stream_the_background_cuts(tmp_path):
    # The foreground agent's stream through app.services.agent_model, cut when a lease takes Qwen: the
    # client sees no normal end, and the server's single slot is free for the background at once.
    from http.client import HTTPConnection, HTTPException
    from types import SimpleNamespace
    import time

    from app.services import agent_model

    weights = _weights(tmp_path)
    runtime = mr.ModelRuntime({"server": str(Path(LLAMA) / "funds-trace-llama-server.exe"), "lowMemory": False,
                               "weights": weights})
    app = SimpleNamespace(state=SimpleNamespace(model_runtime=runtime))
    try:
        described = agent_model.describe(app)
        assert described["available"]
        connection = HTTPConnection("127.0.0.1", app.state.agent_model.port, timeout=120)
        body = {"model": described["model"], "stream": True, "max_tokens": 7000, "ignore_eos": True,
                "temperature": 0, "messages": [{"role": "user", "content": "Once upon a time"}]}
        connection.request("POST", "/v1/chat/completions", body=json.dumps(body), headers={
            "Authorization": f"Bearer {described['apiKey']}", "Content-Type": "application/json"})
        response = connection.getresponse()
        assert response.status == 200
        received = response.read1(65536)
        while received.count(b"data:") < 3:
            received += response.read1(65536)
        started = time.perf_counter()
        with runtime.lease(("qwen35-4b",)) as provider:
            claimed = time.perf_counter() - started
            try:
                while chunk := response.read1(65536):
                    received += chunk
            except (HTTPException, OSError):
                pass
            cut = time.perf_counter() - started
            host, port = provider.endpoints["qwen35-4b"]
            served = time.perf_counter()
            background = HTTPConnection(host, port, timeout=60)
            background.request("POST", "/completion", body=json.dumps({"prompt": "Once", "n_predict": 4}),
                               headers={"Content-Type": "application/json"})
            answer = background.getresponse()
            assert answer.status == 200 and json.loads(answer.read())["content"] is not None
            served = time.perf_counter() - served
        tokens = received.count(b"data:")
        print(json.dumps({"tokens_before_cut": tokens, "claim_s": round(claimed, 3), "cut_s": round(cut, 3),
                          "background_served_s": round(served, 3)}))
        assert b"[DONE]" not in received and tokens < 7000
        assert served < 2
    finally:
        agent_model.close(app)
        runtime.close()
