"""Fetch, check and stage the pinned llama.cpp Windows runtime for the desktop package.

The pin is desktop/llama-runtime.json: one upstream archive by size and SHA-256,
and the exact files (by size and SHA-256) that go into resources/llama. Nothing
else in the archive is installed. Every staged PE file's imports must resolve to
another staged file or to a Windows system DLL.

    python scripts/llama_runtime.py stage <out-dir> [--archive <local zip>]
    python scripts/llama_runtime.py inventory <zip>      # all members, sizes, hashes, PE imports
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PIN = ROOT / "desktop" / "llama-runtime.json"
# DLLs every supported Windows (10 1809+, 11) provides in System32 and the
# runtime's allow-listed PATH reaches. The Universal CRT (api-ms-win-crt-*,
# ucrtbase) is part of the OS since Windows 10. The Visual C++ runtime is not.
SYSTEM_DLLS = {
    "kernel32.dll", "user32.dll", "advapi32.dll", "ws2_32.dll", "bcrypt.dll", "crypt32.dll", "shell32.dll",
    "ole32.dll", "oleaut32.dll", "shlwapi.dll", "ntdll.dll", "secur32.dll", "iphlpapi.dll", "dbghelp.dll",
    "ucrtbase.dll", "version.dll", "winmm.dll", "gdi32.dll", "comdlg32.dll", "psapi.dll", "rpcrt4.dll",
}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def pe_imports(data):
    """Names of the DLLs a PE image imports (normal and delay-load), lower case; None if not PE."""
    if data[:2] != b"MZ":
        return None
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        return None
    sections_count = struct.unpack_from("<H", data, pe + 6)[0]
    optional_size = struct.unpack_from("<H", data, pe + 20)[0]
    optional = pe + 24
    magic = struct.unpack_from("<H", data, optional)[0]
    directories = optional + (112 if magic == 0x20B else 96)
    sections = []
    table = optional + optional_size
    for index in range(sections_count):
        entry = table + 40 * index
        virtual_size, virtual_address, raw_size, raw_pointer = struct.unpack_from("<IIII", data, entry + 8)
        sections.append((virtual_address, max(virtual_size, raw_size), raw_pointer))

    def offset(rva):
        for address, size, raw in sections:
            if address <= rva < address + size:
                return raw + rva - address
        raise ValueError("RVA outside sections")

    def name(rva):
        start = offset(rva)
        return data[start:data.index(b"\0", start)].decode("ascii").lower()

    names = []
    for directory, stride, name_field in ((1, 20, 12), (13, 32, 4)):  # import, delay import
        rva, size = struct.unpack_from("<II", data, directories + 8 * directory)
        if not rva:
            continue
        position = offset(rva)
        while True:
            entry = data[position:position + stride]
            if len(entry) < stride or not any(entry):
                break
            names.append(name(struct.unpack_from("<I", entry, name_field)[0]))
            position += stride
    return sorted(set(names))


def unresolved(files):
    """Imports of staged PE files that neither another staged file nor Windows provides."""
    staged = {name.lower() for name in files}
    missing = {}
    for name, data in files.items():
        for imported in pe_imports(data) or []:
            if (imported not in staged and imported not in SYSTEM_DLLS
                    and not imported.startswith(("api-ms-win-", "ext-ms-win-"))):
                missing.setdefault(name, []).append(imported)
    return missing


def load_pin(path=PIN):
    pin = json.loads(path.read_text(encoding="utf-8"))
    if (pin.get("version") != 1 or not isinstance(pin.get("files"), dict) or pin.get("server") not in pin["files"]
            or any(Path(name).name != name or not name.lower().endswith((".exe", ".dll", ".txt"))
                   for name in pin["files"])):
        raise SystemExit("Invalid llama runtime pin")
    return pin


def fetch(pin, archive=None):
    if archive is None:
        target = Path(tempfile.mkdtemp(prefix="funds-trace-llama-")) / pin["archive"]["name"]
        urllib.request.urlretrieve(pin["archive"]["url"], target)
        archive = target
    data = Path(archive).read_bytes()
    if len(data) != pin["archive"]["bytes"] or sha256(data) != pin["archive"]["sha256"]:
        raise SystemExit("The llama.cpp archive differs from its pin")
    return Path(archive)


def stage(out, archive=None, pin_path=PIN):
    pin = load_pin(pin_path)
    out = Path(out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    files = {}
    with zipfile.ZipFile(fetch(pin, archive)) as source:
        members = {Path(info.filename).name: info for info in source.infolist() if not info.is_dir()}
        for name, expected in pin["files"].items():
            origin = expected.get("from", name)
            data = source.read(members[origin]) if origin in members else (ROOT / origin).read_bytes()
            if len(data) != expected["bytes"] or sha256(data) != expected["sha256"]:
                raise SystemExit(f"{name} differs from its pin")
            files[name] = data
    if missing := unresolved({name: data for name, data in files.items() if name.lower().endswith((".exe", ".dll"))}):
        raise SystemExit(f"Unresolved imports: {json.dumps(missing)}")
    for name, data in files.items():
        (out / name).write_bytes(data)
    return out


def inventory(archive):
    with zipfile.ZipFile(archive) as source:
        for info in sorted(source.infolist(), key=lambda item: item.filename):
            if info.is_dir():
                continue
            data = source.read(info)
            imports = pe_imports(data)
            print(json.dumps({"name": info.filename, "bytes": len(data), "sha256": sha256(data),
                              "imports": imports}, ensure_ascii=False))


def main(argv=None):
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    staging = commands.add_parser("stage")
    staging.add_argument("out")
    staging.add_argument("--archive")
    listing = commands.add_parser("inventory")
    listing.add_argument("archive")
    args = parser.parse_args(argv)
    if args.command == "stage":
        print(stage(args.out, args.archive))
    else:
        inventory(args.archive)


if __name__ == "__main__":
    sys.exit(main())
