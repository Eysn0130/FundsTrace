"""Stage a private synthetic FundsTrace source shell outside the release tree."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import os
import shutil
import subprocess
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runtime import ROOT, check_target, verify

HOST = ROOT / "host"
HOST_NODE = ROOT / "node-v22.22.1-win-x64"
FILES = {
    "uv.zip": (
        "https://files.pythonhosted.org/packages/00/d6/f49e3a48347cadffc5be673c91aa81c411fd67708f1488f87865558f75ee/uv-0.11.5-py3-none-win_amd64.whl",
        "d0c0bc72f40daffe52d4479027bc37e80ed573f3ded59c5b1acd550a78ac8ebb"),
    "electron.zip": (
        "https://github.com/electron/electron/releases/download/v44.7.2/electron-v44.7.2-win32-x64.zip",
        "10a89447ef64ac5cb9f782af48ffd83734a40ae91681259d1048ca3c9e6c5da4"),
    "node22.zip": ("https://nodejs.org/dist/v22.22.1/node-v22.22.1-win-x64.zip",
                   "877cb93829e14fffbbc7903e7d8037336c9a79f3ea43c5d0b8c2379b79da56de")
}


def label(what, state):
    (ROOT / (what + ".status")).write_text(state + "\n", encoding="ascii")


def prepare(name):
    part = ROOT / name
    kind = part.stem
    url, sha = FILES[name]
    try:
        with (ROOT / "logs" / (kind + ".log")).open("ab") as log:
            if not part.exists():
                label(kind, "download")
                tmp = part.with_suffix(".partial")
                subprocess.run(["curl.exe", "-q", "-fsSL", "--retry", "2", "--max-time", "2100",
                                "--connect-timeout", "15", "-o", str(tmp), url], check=True, stderr=log)
                verify(tmp, sha)
                tmp.rename(part)
            verify(part, sha)
            label(kind, "extract")
            dest = ROOT / "electron" if name == "electron.zip" else ROOT
            with ZipFile(part) as z:
                if kind == "uv":
                    uv = ROOT / "uv.exe"
                    asset = next(x for x in z.namelist() if x.endswith("/uv.exe"))
                    uv.write_bytes(z.read(asset))
                else:
                    z.extractall(dest)
            env = dict(os.environ, UV_CACHE_DIR=str(ROOT / "tmp-uv"), npm_config_cache=str(ROOT / "tmp-npm"),
                       npm_config_userconfig=str(ROOT / "no-user.npmrc"), npm_config_globalconfig=str(ROOT / "no-global.npmrc"),
                       PATH=str(HOST_NODE) + os.pathsep + os.environ["PATH"])
            if kind == "uv":
                label(kind, "install")
                subprocess.run([str(uv), "--no-config", "pip", "install", "--no-deps", "--require-hashes",
                                "--only-binary", ":all:", "--python-version", "3.11.9", "--target", str(ROOT / "pylib"),
                                "-r", str(HOST / "requirements-dev.lock")], env=env, cwd=ROOT,
                               check=True, stderr=log, stdout=log)
                (ROOT / "py/python311._pth").write_text("python311.zip\n.\n../pylib\n../host\n../lab\nimport site\n",
                                                        encoding="ascii")
            elif kind == "node22":
                npm = [str(HOST_NODE / "node.exe"), str(HOST_NODE / "node_modules/npm/bin/npm-cli.js")]
                for area in ("desktop", "frontend"):
                    label(kind, area)
                    subprocess.run([*npm, "ci", "--ignore-scripts", "--no-fund", "--no-audit",
                                    *(["--omit=dev"] if area == "desktop" else [])], cwd=HOST / area,
                                   env=env, check=True, stdout=log, stderr=log)
                label(kind, "building")
                subprocess.run([*npm, "run", "build"], cwd=HOST / "frontend", env=env, check=True, stdout=log, stderr=log)
            label(kind, "complete")
    except Exception as exc:
        label(kind, "failed " + type(exc).__name__)
        raise


if __name__ == "__main__":
    check_target()
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(prepare, sys.argv[1:] or FILES))
