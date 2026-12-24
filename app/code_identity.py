"""The identity of the program that froze an import request (maintainer decision P6).

An installed backend carries no application sources and no desktop/package.json,
so the build writes ``MANIFEST`` beside it (scripts/build_desktop_backend.py):
the application version and a digest of the application sources, those of the
Rust module (native/) included. A source run
computes the same two values from its tree. When neither can be read, the
identity is unknown and never matches another start, so a request frozen by
another program is always previewed again rather than run as it was frozen.
"""
import hashlib
import json
from pathlib import Path
import sys
import uuid

MANIFEST = "code-identity.json"
ROOT = Path(__file__).resolve().parents[1]


def _digest(root, paths):
    sources = hashlib.sha256()
    for path in paths:
        sources.update(path.relative_to(root).as_posix().encode() + b"\0" + path.read_bytes() + b"\0")
    return sources.hexdigest()


def _native_paths(root):
    crate = root / "native"
    return [crate / "Cargo.lock", crate / "Cargo.toml", crate / "build.rs", crate / "rust-toolchain.toml",
            *sorted((crate / "src").rglob("*.rs"))]


def native_sources(root=ROOT):
    """The digest of what app/_native is built from; the built module carries it as SOURCES."""
    return _digest(root, _native_paths(root))


def build_manifest(root=ROOT):
    """What the build bundles, computed from a source tree."""
    version = json.loads((root / "desktop" / "package.json").read_text(encoding="utf-8"))["version"]
    return {"version": str(version),
            "sources": _digest(root, [*sorted((root / "app").rglob("*.py")), *_native_paths(root)])}


def _valid(value):
    return (isinstance(value, dict) and isinstance(value.get("version"), str) and value["version"] != ""
            and isinstance(value.get("sources"), str) and len(value["sources"]) == 64)


def load():
    """The version and source digest of this program, or None when they cannot be read."""
    try:
        if getattr(sys, "frozen", False):
            value = json.loads((Path(sys._MEIPASS) / MANIFEST).read_text(encoding="utf-8"))
        else:
            value = build_manifest()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return value if _valid(value) else None


def unknown():
    """An identity no other start shares: an unreadable program counts as different."""
    return {"unknown": uuid.uuid4().hex}
