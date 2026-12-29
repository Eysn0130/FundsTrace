"""Local identity for an independent build of the explicitly named public FT25 package.

No checkout, fetch, controller policy, cache or worker logic. Validate the source
bundle and report *both* executable identities, even on a binary mismatch.
"""
from argparse import ArgumentParser
from hashlib import sha1
import json
from pathlib import Path
import re
import subprocess

from .. import fresh
from ..engine import require
from . import data, guard

ENGINE = data.ROOT/"peer_1ca23a13_ft25"
HOOKS = data.ROOT/"peer_c03aec88_hooks"
EXECUTABLE = ENGINE/"target/release/ft25-runtime"
RECEIPT = data.HERE/"peer_build.json"
LOCAL = "47f7347597a0af008ffb6533d6f8b7f2316af820aa142578033293a7bb9acbe2"
ADVERTISED = "2f4194751c8ae261f007314c2690cb1cf4a13582d257da90c301057d763b9f81"
PACKAGES = {
    ENGINE: ("1ca23a13bce20336ff3c7f56d62d7bd08aabb55b",
             "c3129bdcc469321bd8782e1bc5e3b3280ce93c13e58a3b7b30e959861f74fd60"),
    HOOKS: ("c03aec8838c32b4bc706a906ea11d2dff41778a3",
            "789a6c82fed9d96d3eaf932b5c0adff6df3ff60daec39f7c43e00a520f296acf")
}


def metadata(folder):
    ref, digest=PACKAGES[folder]
    raw=fresh.read(folder/"receipt.json")
    require(fresh.digest(fresh.binary(raw))==digest and raw["ref"]==ref and
            raw["base"].startswith("research/cloud_ai_runtime/"), "wrong source package")
    tree=folder/"source"
    require({str(p.relative_to(tree)) for p in tree.rglob("*") if p.is_file()}==set(raw["files"]),
            "unrecognized adapter files")
    for path,item in raw["files"].items():
        source=tree/path
        require(not Path(path).is_absolute() and source.resolve()==source and
                source.is_relative_to(tree) and not source.stat().st_mode & 0o222 and
                re.fullmatch("[a-zA-Z0-9_./-]+",path), "unsafe file")
        body=source.read_bytes()
        blob=sha1(b"blob "+str(len(body)).encode()+b"\0"+body).hexdigest()
        require(item==dict(sha256=fresh.digest(body),bytes=len(body),blob=blob), "changed source")
    return raw


def executable():
    require(EXECUTABLE.resolve()==EXECUTABLE and EXECUTABLE.is_file() and
            not EXECUTABLE.stat().st_mode & 0o077, "not a private binary")
    body=EXECUTABLE.read_bytes()
    digest=fresh.digest(body)
    require(digest==LOCAL, "new executable requires a new record")
    return dict(sha256=digest, size=len(body), published_hash=ADVERTISED,
                binary_identical=digest==ADVERTISED,
                includes_source_path=str(ENGINE/"source/src/").encode() in body,
                includes_registry_path=str(data.ROOT.parent/"cargo/registry/").encode() in body)


def manifest():
    command=["cargo","build","--manifest-path","source/ft25/engine/Cargo.toml","--release","--offline","--locked"]
    return dict(protocol="ft25-replay-2", packages=[metadata(p) for p in PACKAGES],
                executable=executable(), implementation="independent Linux source build", selected=False,
                build=command, tools={name:subprocess.check_output([name,"--version"],text=True).strip()
                                     for name in ("rustc","cargo")})


def verify():
    raw=RECEIPT.read_bytes()
    result=manifest()
    require(fresh.binary(result)==raw,"different sources, binary, or build environment")
    return fresh.digest(raw)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("--record",action="store_true")
    if cli.parse_args().record:
        guard.record(RECEIPT,manifest())
    print(verify(),executable())
