"""Optional continuation of one interrupted, local-only verification.

A complete measurement has a zero-exit producer and a parsed, unique-key
JSON object. Reuse only a contiguous prefix of those measurements. Every
business assertion still runs, and an incomplete stage starts from scratch.
"""
from hashlib import sha256
import json
import re
import sys

from .verify import require, unique_keys


def digest(data):
    return sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


def read(path):
    require(path.is_file() and not path.is_symlink(), "invalid local checkpoint")
    return path.read_bytes()


def write(path, data):
    with path.open("xb") as f:
        f.write(data)


def parent(scratch, name):
    require(re.fullmatch(r"verify-[a-z0-9_]{8}", name) is not None, "invalid private run name")
    folder = scratch / name
    require(folder.is_dir() and not folder.is_symlink() and folder.resolve().parent == scratch.resolve()
            and not (folder/"evidence.json").exists(), "require an unfinished private run")
    return folder


class Continuation:
    def __init__(self, archive, previous, runtime, target):
        # Re-read the locked runtime on every start. A published target binds a
        # check to its own replay. A measurement cannot be resumed as a check.
        self.archive = archive
        self.previous = parent(archive.parent, previous) if previous is not None else None
        seed = {"format": 1, "runtime": digest(canonical(runtime)),
                "target": None if target is None else digest(target)}
        if self.previous:
            raw = read(self.previous / "execution.json")
            header = json.loads(raw, object_pairs_hook=unique_keys)
            seed["origin"] = header["origin"]
            require(raw == canonical(seed), "different code, runtime or replay target")
        else:
            seed["origin"] = archive.name
        header = canonical(seed)
        write(archive / "execution.json", header)
        self.chain = digest(header)

    def measure(self, name, run):
        require(re.fullmatch(r"[a-z_]+( [a-z_-]+)?", name) is not None, "invalid stage")
        key = name.replace(" ", "-")
        path = self.archive / (key+".json")
        mark = key+".done"
        if self.previous and (self.previous/mark).exists():
            data = read(self.previous/path.name)
            self.advance(name, data)
            require(read(self.previous/mark) == self.chain.encode(), "altered or reordered stage "+name)
            observed = json.loads(data, object_pairs_hook=unique_keys)
            require(type(observed) is dict, "non-object measurement")
            write(path, data)
            print("resumed", name, file=sys.stderr, flush=True)
        else:
            self.previous = None
            observed = run(name, self.archive)
            data = read(path)
            require(type(observed) is dict and observed == json.loads(data, object_pairs_hook=unique_keys),
                    "lost measurement "+name)
            self.advance(name, data)
        write(self.archive/mark, self.chain.encode())
        return observed

    def advance(self, name, data):
        self.chain = digest(canonical([self.chain, name, digest(data)]))
