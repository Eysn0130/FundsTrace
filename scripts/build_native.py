"""Build app/_native, the Rust module of native/, for this machine's Python.

Needs rustup (https://rustup.rs), which installs the toolchain native/rust-toolchain.toml
names. The crates are the ones native/Cargo.lock pins by checksum. Nothing is installed
into the Python environment: the module is one file in app/, ignored by Git.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import code_identity  # noqa: E402

BUILT = {"win32": "_native.dll", "darwin": "lib_native.dylib"}.get(sys.platform, "lib_native.so")
MODULE = ROOT / "app" / ("_native.pyd" if sys.platform == "win32" else "_native.abi3.so")


def build():
    """Compile the module into app/ and return its path."""
    target = ROOT / "build" / "native"
    sources = code_identity.native_sources(ROOT)
    environment = {**os.environ, "CARGO_TARGET_DIR": str(target), "FUNDS_TRACE_NATIVE_SOURCES": sources,
                   "PYO3_PYTHON": sys.executable, "PYO3_BUILD_EXTENSION_MODULE": "1"}
    # Run inside native/ so that rustup reads its rust-toolchain.toml.
    subprocess.run(["cargo", "build", "--release", "--locked"], cwd=ROOT / "native", env=environment, check=True)
    fresh = MODULE.with_name(MODULE.name + ".new")
    shutil.copyfile(target / "release" / BUILT, fresh)
    os.replace(fresh, MODULE)
    check = "from app import _native; print(_native.SOURCES)"
    loaded = subprocess.run([sys.executable, "-c", check], cwd=ROOT, check=True, capture_output=True, text=True)
    if loaded.stdout.strip() != sources:
        raise SystemExit("The built module does not carry the digest of its sources")
    print(f"Built {MODULE.relative_to(ROOT)} from sources {sources[:12]}")
    return MODULE


if __name__ == "__main__":
    build()
