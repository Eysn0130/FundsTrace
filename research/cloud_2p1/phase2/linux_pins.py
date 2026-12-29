"""Reproduce the reviewed Linux product inputs. No inference and no network at verification."""
from hashlib import file_digest
import json
import os
from pathlib import Path
import platform
import subprocess
import tarfile

from .acquire import ROOT, PRIVATE, PIN, MODELS, checked, digest, entries
from .engine import require

ARCHIVE = "llama-b12548-bin-ubuntu-x64.tar.gz"
ARCHIVE_SHA = "e98e27262d2406be5f0cd7681c7918ba143d1851feefc314dbbd9369aaf2dce4"
COMMIT = "f8caa5ea30b5775512906ae3b7ee53b21a7a6e1d"
NODE = PRIVATE / "pins/node"
SERVER = PRIVATE / "llama/llama-server"
TREE = PRIVATE / "review-tree"
PROFILE = ROOT / "desktop/review-runtime/profile"
RUNTIME = ROOT / "desktop/harness/runtime"


def validate_llama():
    archive = PRIVATE / "pins" / ARCHIVE
    require(platform.system() == "Linux" and platform.machine() == "x86_64" and
            digest(archive) == ARCHIVE_SHA, "Linux b12548 archive")
    with tarfile.open(archive, "r|gz") as files:
        found = set()
        for item in files:
            if item.isdir():
                continue
            name = Path(item.name)
            require(name.parent.as_posix() == "llama-b12548" and name.name not in found, "archive layout")
            found.add(name.name)
            entry = SERVER.parent / name.name
            if item.issym():
                require(entry.is_symlink() and os.readlink(entry) == item.linkname
                        and entry.resolve().parent == SERVER.parent, "invalid runtime link")
            else:
                require(item.isfile() and not entry.is_symlink()
                        and file_digest(files.extractfile(item), "sha256").hexdigest() == digest(entry),
                        "runtime changed")
    require({p.name for p in SERVER.parent.iterdir()} == found and SERVER.name in found, "extra runtime material")
    version = subprocess.check_output([SERVER, "--version"], env={"PATH": "/usr/bin:/bin"},
                                      stderr=subprocess.STDOUT, timeout=30).decode()
    require("build 12548, commit " + COMMIT[:9] in version, "server mismatch")
    return dict(archive=ARCHIVE, sha256=ARCHIVE_SHA, executable=digest(SERVER), commit=COMMIT,
                url="https://github.com/ggml-org/llama.cpp/releases/download/b12548/" + ARCHIVE)


def reviewed():
    pins = json.loads((RUNTIME / "reviewed.json").read_bytes())
    linux = pins["linux-x64-glibc"]
    require(digest(RUNTIME / "package-lock.json") == pins["lockSha256"] and
            digest(NODE) == linux["nodeSha256"] and digest(TREE / "manifest.json") == linux["manifestSha256"],
            "unreviewed Node or Harness")
    return linux


def full_tree():
    linux = reviewed()
    code = """const {verifyNode, verifyStage}=require('./verify.cjs')
    Promise.all([verifyNode(process.argv[1]), verifyStage(process.argv[2])])
       .then(([,m])=>console.log(m.manifestSha256))
       .catch(()=>{process.exitCode=1})"""
    receipt = subprocess.check_output([NODE, "-e", code, NODE, TREE], cwd=RUNTIME,
                                      env={"PATH": "/usr/bin:/bin"}, timeout=1200)
    require(receipt.decode().strip() == linux["manifestSha256"], "Harness inventory changed")
    return linux


def verified_weights():
    directory = PRIVATE / "models"
    records, weights = {}, {}
    for role, item in entries().items():
        path = checked(directory / item["name"], item)
        weights[role] = dict(path=str(path), bytes=item["bytes"], sha256=item["sha256"])
        records[path.name] = dict(bytes=item["bytes"], sha256=item["sha256"], mtimeMs=path.stat().st_mtime_ns/1e6)
    require(tuple(weights) == MODELS, "model set")
    verification = directory / "verified.json"
    expected = {"version": 1, "files": records}
    if not verification.exists():
        with verification.open("x") as stream:
            json.dump(expected, stream)
    require(not verification.is_symlink() and json.loads(verification.read_bytes()) == expected, "stale model receipt")
    return weights


def measure():
    runtime = validate_llama()
    verified_weights()
    receipt = full_tree()
    return dict(phase="Linux diagnostic only", server=runtime, manifest=PIN,
                models={key: {name: item[name] for name in ("name", "bytes", "sha256")}
                        for key, item in entries().items()}, reviewed=receipt)


if __name__ == "__main__":
    print(json.dumps(measure(), sort_keys=True, indent=2))
