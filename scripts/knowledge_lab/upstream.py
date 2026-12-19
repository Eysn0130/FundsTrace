"""Validate pinned inputs on Windows. --latest discovers versions without installing or switching them."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent
import runtime as rt
from sources import LOCK, selected, check


def check_inputs(previous=False):
    spec = "previous" if previous else "weknora"
    base = rt.ROOT / "previous" if previous else rt.ROOT
    source = dict(selected(base / "weknora"))
    wk = check(source, spec)
    dsh = LOCK["dsh"]
    harness = rt.ROOT / "harness"
    package = rt.read(harness / "package.json")
    if package["dependencies"][dsh["package"]] != dsh["version"] or dsh["commit"] not in (harness / "stage.py").read_text("utf8"):
        raise ValueError("Review the current DSH pin")
    approved = rt.read(harness / "reviewed.json")
    rt.verify(harness / "package-lock.json", approved["lockSha256"])
    return {"upstream_files": len(source), "upstream_inputs": wk, "dsh_lock": approved["lockSha256"],
            "dsh_version": dsh["version"], "weknora_version": LOCK[spec]["tag"],
            "weknora_commit": LOCK[spec]["commit"]}


def public_versions():
    result = {}
    for name in ("weknora", "dsh", "tolaria"):
        pin = LOCK[name]
        url = ("https://registry.npmjs.org/@deepseek-ai%2Fdsh/latest" if name == "dsh" else
               "https://api.github.com/repos/" + pin["repo"] + "/releases/latest")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "FundsTrace-Lite-source-review"})
            with urllib.request.urlopen(req, timeout=20) as response:
                body = json.loads(response.read(8 * 1024 * 1024))
            tag = body["version" if name == "dsh" else "tag_name"]
            if not isinstance(tag, str) or not re.fullmatch(r"[a-zA-Z0-9.+_-]{1,65}", tag):
                raise ValueError("Invalid upstream version")
            frozen = pin.get("tag", pin.get("version"))
            result[name] = {"pinned": frozen, "latest": tag, "different": tag != frozen}
        except Exception as exc:
            result[name] = {"unavailable": type(exc).__name__}
    return result


def main():
    report = {"memory_gib": rt.check_target(), "cpu": os.cpu_count(), "id": "upstream-check",
              "utc": datetime.now(timezone.utc).isoformat(), **check_inputs()}
    print("inputs", report, flush=True)
    agent.check_runtime()
    pins = rt.read(rt.ROOT / "harness/reviewed.json")["win32-x64"]
    report.update(dsh_inventory=True, dsh_packages=pins["installedPackages"], dsh_files=pins["files"],
                  dsh_manifest=pins["manifestSha256"], binary=rt.digest(rt.WK), binary_bytes=rt.WK.stat().st_size)
    info = subprocess.check_output([str(rt.ROOT / "go/bin/go.exe"), "version", "-m", str(rt.WK)], cwd=rt.ROOT,
                                   env=dict(os.environ, GOENV="off", GOTOOLCHAIN="local")).decode("utf8")
    for marker in ("go1.26.12", "github.com/Tencent/WeKnora/cmd/server", "sqlite_fts5", "CGO_ENABLED=1",
                   "GOOS=windows", "GOARCH=amd64"):
        if marker not in info:
            raise ValueError("Incorrect build info " + marker)
    report["windows_lite"] = True
    report["gguf"] = {}
    default = next(x for x in rt.read(rt.ROOT / "pins/model-manifest.json")["files"] if x["id"] == rt.ALIAS)
    for model in (default, rt.EMBED, rt.NINE):
        path = rt.ROOT / model["name"]
        if model == rt.NINE and not path.is_file():
            continue
        rt.verify(path, model["sha256"])
        report["gguf"][model["id"]] = {"bytes": path.stat().st_size, "sha256": model["sha256"]}
    report["runtime"] = rt.read(rt.ROOT / "pins/llama-runtime.json")["release"]
    rt.pinned_llama()
    print("Windows build, DSH inventory and model hashes verified", flush=True)
    if "--latest" in sys.argv:
        report["upstream"] = public_versions()
        print(report["upstream"], flush=True)
    report["complete"] = True
    rt.write(rt.ROOT / "logs/upstream-check.json", report)


if __name__ == "__main__":
    if sys.argv[1:] in (["--build-inputs"], ["--previous-inputs"]):
        rt.check_target()
        pins = check_inputs(sys.argv[1] == "--previous-inputs")
        if not re.fullmatch(r"v[\d.]+", pins["weknora_version"]) or not re.fullmatch("[a-f0-9]{40}", pins["weknora_commit"]):
            raise ValueError("Unexpected upstream ref")
        print(pins["weknora_version"], pins["weknora_commit"])
    else:
        main()
