"""Throwaway probe (never merged): llama.cpp b12548 Windows CPU vs Vulkan package.

Synthetic questions only. Compares /v1/systemone replies byte for byte across
the CPU package, the Vulkan package with --device none, and the Vulkan package
without it, on a runner with no GPU.
"""
import hashlib, json, os, subprocess, sys, time, urllib.request, zipfile
from pathlib import Path

ROOT = Path(os.environ.get("RUNNER_TEMP", ".")) / "probe"
ROOT.mkdir(parents=True, exist_ok=True)
TAG = "b12548"
BASE = f"https://github.com/ggml-org/llama.cpp/releases/download/{TAG}/llama-{TAG}-bin-win-"
MODEL = ("https://huggingface.co/LiquidAI/d1-2B-GGUF/resolve/4a181094d1b6addfaa3a0956f78e7ab2aa406a0c/d1-2B-Q4_K_M.gguf",
         1099629888, "adca5789ad30ae6027e8e936749bb9f19673097492ab26fa1c5b69643ca50b4b")
COMMON = ["--host", "127.0.0.1", "--offline", "--no-webui", "--no-slots", "--parallel", "1", "--no-cache-prompt",
          "--ctx-size", "8192", "--gpu-layers", "0", "--log-disable", "--batch-size", "8192", "--ubatch-size", "8192",
          "--threads", str(os.cpu_count())]


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fetch(url, path):
    if not path.exists():
        urllib.request.urlretrieve(url, path)
    return path


def unpack(kind):
    archive = fetch(BASE + f"{kind}-x64.zip", ROOT / f"{kind}.zip")
    target = ROOT / kind
    with zipfile.ZipFile(archive) as z:
        z.extractall(target)
        names = sorted(z.namelist())
    print(f"[{kind}] zip sha256={sha(archive)} bytes={archive.stat().st_size} files={len(names)}")
    return target, names


def payloads():
    narrow = {"state": "只根据给出的业务范围及原件。\n" + json.dumps({"原件": {"W1": "合成：2026-01-02 转入 100.00 元"}},
                                                                  ensure_ascii=False),
              "questions": {"choice": {"type": "choice", "instructions": "这笔是入账吗？",
                                       "criteria": {"Y": "是入账", "N": "是出账", "DEFER": "不能判定"}}}}
    columns = {f"C{i}": {"表头": f"合成列{i}", "样值": [f"{i:04d}-{j}" for j in range(6)]} for i in range(1, 46)}
    wide = {"state": "只依据当前原列判断用途。\n" + json.dumps(columns, ensure_ascii=False),
            "questions": {f"C{i}": {"type": "choice", "instructions": f"[C{i}] 是交易金额列吗？",
                                    "criteria": {"Y": "是", "N": "不是", "U": "不能判定"}} for i in range(1, 46, 9)}}
    return {"narrow": narrow, "wide": wide}


def run(label, folder, extra, model):
    server = folder / "llama-server.exe"
    listed = subprocess.run([str(server), "--list-devices"], capture_output=True, text=True, cwd=folder, timeout=120)
    print(f"[{label}] --list-devices rc={listed.returncode}\n{listed.stdout.strip()}\n{listed.stderr.strip()[-600:]}")
    port = 18800 + len(label)
    proc = subprocess.Popen([str(server), "--model", str(model), "--alias", "d1-2b", "--port", str(port), *COMMON, *extra],
                            cwd=folder, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        started = time.monotonic()
        while True:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as r:
                    if r.status == 200:
                        break
            except Exception:
                pass
            if proc.poll() is not None or time.monotonic() - started > 300:
                raise SystemExit(f"[{label}] server did not become healthy rc={proc.poll()}")
            time.sleep(0.5)
        print(f"[{label}] healthy after {time.monotonic() - started:.1f}s")
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/props", timeout=10) as r:
            props = json.load(r)
        print(f"[{label}] build={props.get('build_info')} alias={props.get('model_alias')} slots={props.get('total_slots')}")
        replies = {}
        for name, body in payloads().items():
            request = urllib.request.Request(f"http://127.0.0.1:{port}/v1/systemone", json.dumps(body).encode(),
                                             {"Content-Type": "application/json"})
            began = time.monotonic()
            with urllib.request.urlopen(request, timeout=600) as r:
                raw = r.read()
            value = json.loads(raw)
            stable = {"answers": value.get("answers"), "usage": {k: v for k, v in (value.get("usage") or {}).items()
                                                                 if "token" in k}}
            replies[name] = json.dumps(stable, sort_keys=True, ensure_ascii=False)
            print(f"[{label}] {name}: {time.monotonic() - began:.1f}s usage={stable['usage']} "
                  f"sha={hashlib.sha256(replies[name].encode()).hexdigest()[:16]}")
        return replies
    finally:
        proc.kill()
        proc.wait(30)


def main():
    model = fetch(MODEL[0], ROOT / "d1-2B-Q4_K_M.gguf")
    assert model.stat().st_size == MODEL[1] and sha(model) == MODEL[2], "model hash mismatch"
    cpu, cpu_names = unpack("cpu")
    vk, vk_names = unpack("vulkan")
    print("vulkan minus cpu:", sorted(set(vk_names) - set(cpu_names)), "cpu minus vulkan:", sorted(set(cpu_names) - set(vk_names)))
    same = [n for n in cpu_names if n in vk_names and not n.endswith("/") and sha(cpu / n) != sha(vk / n)]
    print("shared files that differ:", same)
    results = {"cpu": run("cpu", cpu, [], model),
               "vulkan-device-none": run("vulkan-device-none", vk, ["--device", "none"], model),
               "vulkan-default": run("vulkan-default", vk, [], model)}
    base = results["cpu"]
    for label, replies in results.items():
        print(f"{label}: identical to cpu = {replies == base}")
    print(json.dumps(base, ensure_ascii=False)[:2000])


if __name__ == "__main__":
    main()
