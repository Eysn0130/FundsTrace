"""Question-only boundary, immutable per-attempt checkpoints and build bindings.

This module has no key or seed loader. The scoring entry lives separately.
"""
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from .engine import BINARY, PRIVATE, Original, require
from .freeze import HERE

PIN = "d8e8e1b78ea8099fb5ecc665280c7637ea58a96d28e44478581c4ecac4267182"
POLICY = dict(direction="columns", issuer="issuer", window="routes")
ARMS = ("rules", "single", "two")
ROOT = HERE.parents[2]
BASE = PRIVATE / "experiments"
AUTH = ("engine.py", "composition.py", "scopes.py", "inventory.py", "intake.py", "columns.py", "issuer.py",
        "routes.py", "ordinary.py", "postings.py", "columns_audit.py", "issuer_audit.py", "routes_audit.py", "material.py", "measure.py",
        "linux_review.py", "linux_runtime.py", "linux_pins.py", "acquire.py", "loopback.cjs", "review_budget.cjs", "fresh.py",
        "compare.py", "settlement.py", "last_reopen.py", "observe.py", "readback.py", "commitment.json", "linux_pins.json",
        "compact.py", "matrix.py", "packet_audit.py", "review_audit.py", "candidate.py", "seal.py", "holdbacks.py", "freeze.py", "scoring.py")


def binary(data):
    return (json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)+"\n").encode()


def digest(data):
    return sha256(data).hexdigest()


def save(file, value):
    require(file.resolve() == file and file.is_relative_to(PRIVATE), "private checkpoints only")
    raw = binary(value)
    with file.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return digest(raw)


def read(path):
    require(path.resolve() == path and path.is_relative_to(PRIVATE), "private checkpoint")
    raw = path.read_bytes()
    result = json.loads(raw)
    require(raw == binary(result), "different encoding or partial checkpoint")
    return result


@dataclass(frozen=True)
class Sample:
    kind: str
    bodies: tuple
    ids: tuple = ()
    manifest: tuple = ()

    def originals(self):
        return tuple(map(Original.upload, self.bodies))

    def identity(self):
        return dict(kind=self.kind, digests=[x.digest for x in self.originals()],
                    manifest_sha256=digest(binary([self.ids, self.manifest])))


def questions():
    raw = (HERE / "commitment.json").read_bytes()
    require(digest(raw) == PIN, "commitment changed")
    path = PRIVATE / "blind" / "questions.json"
    sealed = read(path)
    require(digest(binary(sealed)) == json.loads(raw)["questions_sha256"], "different questions")
    require(Counter(v["kind"] for v in sealed.values()) == {k: 8 for k in POLICY}, "incomplete population")
    result = {}
    for token, prompt in sealed.items():
        require(re.fullmatch("[a-f0-9]{32}", token), "invalid position")
        item = Sample(prompt["kind"], tuple(b.encode() for b in prompt["bodies"]),
                      tuple(prompt.get("ids", ())), tuple(prompt.get("manifest", ())))
        require(len(item.bodies) == (2 if item.kind == "issuer" else 1), "wrong inventory")
        result[token] = item
    return result


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT).decode().strip()


def sources():
    rust = HERE.parent / "rust"
    parent = HERE.parent
    files = [HERE / name for name in AUTH] + [rust / "Cargo.toml", rust / "Cargo.lock",
                *sorted((rust / "src").rglob("*.rs")), *sorted(parent.glob("*.py")), parent/"evidence.json"]
    names = [str(file.relative_to(ROOT)) for file in files]
    require(not git("status", "--porcelain", "--", *names), "unpublished build changes")
    require(git("branch", "--show-current") == "codex/cloud-2p1-evidence", "branch")
    product = ("app", "desktop", "tests", ":(glob)research/cloud_2p1/*.py","research/cloud_2p1/evidence.json")
    require(not git("diff", "--name-only", "53e757aacd565097c9736a8427621f932a6ffa74", "--", *product)
            and not git("status","--porcelain","--",*product), "changed product or frozen prior source")
    return {n: digest((ROOT / n).read_bytes()) for n in names}


def fingerprint():
    return dict(source_sha256=digest(binary(sources())), binary_sha256=digest(BINARY.read_bytes()),
                product_trees={k:git("rev-parse","HEAD:"+k) for k in ("app","desktop","tests")},
                experiment=PIN, policies=POLICY, arms=list(ARMS))


def folder(name):
    loc = BASE / name
    require(re.fullmatch(r"trial-[a-z0-9_]{8}", name) and loc.resolve() == loc and loc.is_dir()
            and loc.stat().st_uid == os.getuid() and not loc.stat().st_mode & 0o077, "untrusted experiment")
    return loc


def create():
    require(PRIVATE.resolve() == PRIVATE and BASE.resolve() == BASE, "unsafe experiment path")
    BASE.mkdir(mode=0o700, exist_ok=True)
    build = fingerprint()
    members = {k: sample.identity() for k, sample in questions().items()}
    loc = Path(tempfile.mkdtemp(prefix="trial-", dir=BASE))
    save(loc / "design.json", dict(build=build, revision=git("rev-parse", "HEAD"), members=members))
    return loc


def verify(loc):
    require(folder(loc.name) == loc, "unsafe trial")
    design = read(loc / "design.json")
    require(design["build"] == fingerprint(), "candidate drift")
    members = questions()
    require(design["members"] == {k: sample.identity() for k, sample in members.items()}, "samples changed")
    return members
