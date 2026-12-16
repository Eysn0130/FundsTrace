"""Recreate an isolated synthetic-only development instance from the frozen bundle."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import zipfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import runtime as rt
from sources import check, selected, LOCK

ROOT = rt.ROOT


def verify_bundle(root):
    wk = check(dict(selected(root / "weknora")), "weknora")
    public = {}
    for name in ("host", "harness", "profile", "pins"):
        public.update({name + "/" + path: data for path, data in selected(root / name)})
    sha = check(public, "fundstrace")
    return {"host": sha, "upstream": wk, "panel": check(dict(selected(root / "panel")),"home"),
            "menu": check(dict(selected(root / "dsh-menu")),"menu")}


def fetch(name, expected, url):
    dest = ROOT / name
    if not dest.is_file():
        print("Downloading", name, flush=True)
        temp = dest.with_suffix(".part")
        subprocess.run(["curl.exe", "-q", "-fsSL", "--retry", "2", "--connect-timeout", "20",
                        "--proto", "=https", "--proto-redir", "=https", "--max-time", "3600",
                        "-o", str(temp), url], check=True, cwd=ROOT)
        rt.verify(temp, expected)
        temp.rename(dest)
    rt.verify(dest, expected)
    return dest


def run(*args, capture=False):
    return subprocess.run(args, cwd=ROOT, check=True, text=True,
                          stdout=subprocess.PIPE if capture else None).stdout


def capacity(root, models):
    """The 30 GiB budget includes the models. Count only already verified local weights."""
    free = shutil.disk_usage(root).free
    needed = 30 * 1024**3
    reusable = 0
    if free < needed:
        for model in models:
            file = root / model["name"]
            if file.is_file() and file.resolve() == file:
                rt.verify(file, model["sha256"])
                reusable += file.stat().st_size
    if free < 21 * 1024**3 or free + reusable < needed:
        raise ValueError("Allow 30 GiB for setup, including any verified preloaded model files")
    print("Storage verified", free, "free bytes,", reusable, "verified model bytes counted", flush=True)


def build():
    rt.check_target()
    if (ROOT / ".git").exists() or (ROOT / "test2").exists() or HERE != ROOT / "lab":
        raise ValueError("Extract the isolated source archive in a fresh folder")
    if " " in str(ROOT) or not str(ROOT).isascii():
        raise ValueError("Use a short ASCII path without spaces for the Windows CGO include path")
    proof = verify_bundle(ROOT)
    print("Source trees verified", proof, flush=True)
    if "--verify-only" in sys.argv:
        return
    scratch = ROOT / "scratch"
    scratch.mkdir(exist_ok=True)
    (ROOT / "logs").mkdir(exist_ok=True)
    os.environ.update(TEMP=str(scratch), TMP=str(scratch), TMPDIR=str(scratch))
    rt.write(ROOT / "logs/build-inputs.json", proof)
    approved = rt.read(ROOT / "harness/reviewed.json")["win32-x64"]
    spec = next(x for x in rt.read(ROOT / "pins/model-manifest.json")["files"] if x["id"] == rt.ALIAS)
    capacity(ROOT, [spec, rt.EMBED] + ([rt.NINE] if "--9b" in sys.argv else []))
    fetch(spec["name"], spec["sha256"], next(x["url"] for x in spec["sources"] if x["id"] == "modelscope"))
    for model, asset in (
        (rt.EMBED, "Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/a6804f0dece24ece939f52ffa3316fd650ca1839/"),
        (rt.NINE, "lmstudio-community/Qwen3.5-9B-GGUF/resolve/f80030cb4e11685609d0fd3bd87b75f2e98075b0/")):
        if model == rt.NINE and "--9b" not in sys.argv:
            continue
        fetch(model["name"], model["sha256"], "https://modelscope.cn/models/" + asset + model["name"])
    markdown = LOCK["marked"]
    fetch(markdown["name"], markdown["sha256"], markdown["url"])
    llama = rt.read(ROOT / "pins/llama-runtime.json")["archive"]
    fetch(llama["name"], llama["sha256"], llama["url"])
    go = "go1.26.12.windows-amd64.zip"
    fetch(go, "9c7ccefaccc9865cc5493fb02f6eddc053d45acbc6e86f30ab6c400613d7fcf4", "https://dl.google.com/go/" + go)
    node = fetch(approved["archive"], approved["archiveSha256"], "https://nodejs.org/dist/v24.22.3/" + approved["archive"])
    with zipfile.ZipFile(node) as archive:
        archive.extractall(ROOT)
    rt.verify(rt.NODE, approved["nodeSha256"])
    if not (ROOT / "dsh").exists():
        receipt = run(sys.executable, "-I", "-u", "harness/stage.py", "--node", rt.NODE,
                      "--target", "win32-x64", capture=True)
        stage = Path(receipt.strip()).resolve(strict=True)
        if stage.parent != scratch or not stage.name.startswith("fundstrace-harness-stage-"):
            raise ValueError("Unknown staged runtime")
        rt.verify(stage / "manifest.json", approved["manifestSha256"])
        stage.rename(ROOT / "dsh")
    run("cmd.exe", "/d", "/c", "lab\\build.cmd")
    run(sys.executable, "-u", "lab/prepare_host.py")
    run(sys.executable, "-u", "lab/prepare_home.py")
    run("cmd.exe", "/d", "/c", "lab\\web-assets.cmd")
    run("cmd.exe", "/d", "/c", "lab\\documents.cmd")
    run(sys.executable, "-u", "lab/upstream.py")
    run(sys.executable, "-u", "lab/checks.py", "--offline")
    run(sys.executable, "-u", "lab/check_staging.py")
    import desktop
    desktop.configure()
    run(ROOT / "node-v22.22.1-win-x64/node.exe", "lab/web/check-editor.mjs")
    run(ROOT / "node-v22.22.1-win-x64/node.exe", "lab/web/check-library.mjs")
    run(ROOT / "node-v22.22.1-win-x64/node.exe", "lab/web/check-saving.mjs")
    import library
    library.seed(ROOT / "test2")


if __name__ == "__main__":
    build()
