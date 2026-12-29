"""Install missing, pinned Linux inputs under the private root. Never replace existing files."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile

from . import acquire, linux_pins as pins
from .engine import PRIVATE, require


def download(url, path, expected):
    require(path.resolve() == path, "untrusted download path")
    if not path.exists():
        with path.open("xb") as out:
            subprocess.run(["curl", "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
                            "--connect-timeout", "20", "--max-time", "600", url], stdout=out, check=True)
    require(pins.digest(path) == expected, "wrong archive")
    return path


def runtime():
    folder = PRIVATE / "pins"
    folder.mkdir(exist_ok=True, mode=0o700)
    target = pins.SERVER.parent
    file = download("https://github.com/ggml-org/llama.cpp/releases/download/b12548/" + pins.ARCHIVE,
                    folder / pins.ARCHIVE, pins.ARCHIVE_SHA)
    if not target.exists():
        target.mkdir(mode=0o700)
        with tarfile.open(file, "r:gz") as files:
            for part in files:
                if part.isdir():
                    continue
                name = Path(part.name)
                require(name.parent.as_posix() == "llama-b12548" and name.name not in ("", ".", ".."),
                        "unsafe archive member")
                item = target / name.name
                if part.issym():
                    require(Path(part.linkname).name == part.linkname and part.linkname not in ("", ".", ".."),
                            "unexpected link")
                    item.symlink_to(part.linkname)
                else:
                    require(part.isfile(), "unexpected type")
                    with item.open("xb") as out:
                        shutil.copyfileobj(files.extractfile(part), out)
                    item.chmod(0o700 if part.mode & 0o111 else 0o600)
    pins.validate_llama()


def harness(*, offline):
    from desktop.harness.runtime import stage
    platform = "linux-x64-glibc"
    policy = json.loads((pins.RUNTIME / "reviewed.json").read_bytes())
    linux = policy[platform]
    require(pins.digest(pins.RUNTIME / "package-lock.json") == policy["lockSha256"], "lock mismatch")
    name = linux["archive"]
    require(name == "node-v24.22.3-linux-x64.tar.xz", "unregistered Node build")
    file = download("https://nodejs.org/dist/v24.22.3/" + name, PRIVATE / "pins" / name, linux["archiveSha256"])
    if not pins.NODE.exists():
        with tarfile.open(file, "r:xz") as files, pins.NODE.open("xb") as out:
            node = files.getmember("node-v24.22.3-linux-x64/bin/node")
            require(node.isfile(), "unexpected node archive")
            shutil.copyfileobj(files.extractfile(node), out)
        pins.NODE.chmod(0o700)
    require(pins.NODE.resolve() == pins.NODE and pins.digest(pins.NODE) == linux["nodeSha256"], "Node mismatch")
    if not pins.TREE.exists():
        source = PRIVATE / "review-install"
        npm = Path(shutil.which("npm")).resolve(strict=True)
        env = dict(PATH="/usr/bin:/bin", HOME=str(PRIVATE / "tmp"), TMPDIR=str(PRIVATE / "tmp"),
                   npm_config_cache=str(PRIVATE.parent / "npm"), npm_config_update_notifier="false")
        require(subprocess.check_output([pins.NODE, npm, "--version"], env=env).strip() == b"11.19.1",
                "npm 11.19.1 required")
        if not source.exists():
            source.mkdir(mode=0o700)
            for copy in ("package.json", "package-lock.json"):
                shutil.copyfile(pins.RUNTIME / copy, source / copy)
            subprocess.run([pins.NODE, npm, "ci", *(["--offline"] if offline else []),
                            "--ignore-scripts", "--no-bin-links", "--include=optional", "--no-audit", "--no-fund",
                            "--registry=https://registry.npmjs.org", "--os=linux", "--cpu=x64", "--libc=glibc"],
                           env=env, cwd=source, check=True)
        require(pins.digest(source / "package-lock.json") == policy["lockSha256"], "unexpected installation")
        pins.TREE.mkdir(mode=0o700)
        require(stage.inventory(source, pins.TREE, platform) == linux["manifestSha256"], "unreviewed CLI")
    return pins.full_tree()


def main():
    ap = ArgumentParser()
    ap.add_argument("--offline-npm", action="store_true", help="use the existing private npm cache")
    ap.add_argument("--include-weights", action="store_true", help="also download all three manifest models")
    args = ap.parse_args()
    require(Path.cwd() == acquire.ROOT and PRIVATE.resolve() == PRIVATE, "private checkout required")
    os.umask(0o077)
    PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    (PRIVATE / "tmp").mkdir(mode=0o700, exist_ok=True)
    runtime()
    print("verified", pins.COMMIT, flush=True)
    print("verified", harness(offline=args.offline_npm)["manifestSha256"], flush=True)
    if args.include_weights:
        for item in acquire.entries().values():
            acquire.stage(item)
        print("verified", sorted(pins.verified_weights()), flush=True)


if __name__ == "__main__":
    main()
