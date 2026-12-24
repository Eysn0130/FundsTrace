"""Fetch, check and stage the pinned llama.cpp Windows runtime for the desktop package.

The pin is desktop/llama-runtime.json: one upstream archive by size and SHA-256,
and the exact files (by size and SHA-256) that go into resources/llama. Nothing
else in the archive is installed. The Visual C++ runtime the server imports is
not in the archive: its file names and minimum version are pinned (crt), and the
files come from scripts/harvest-vc-runtime.ps1 with their hashes in its receipt.
Every staged PE file's imports must resolve to another staged file or to a
Windows system DLL.

    python scripts/llama_runtime.py stage <out-dir> --crt <harvest-dir> --receipt <file> [--archive <local zip>]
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
# Exactly the System32 DLLs the pinned b12548 files import, besides the api-ms-win-* sets (the Universal CRT is
# part of Windows since 10; the Visual C++ runtime is not). A new import fails staging until it is reviewed here.
SYSTEM_DLLS = {"kernel32.dll", "advapi32.dll", "psapi.dll", "crypt32.dll", "ws2_32.dll"}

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
            # Only the optional backend can depend on the installed GPU
            # driver's loader. CPU startup must work without this DLL.
            if name == "funds-trace-vulkan.dll" and imported == "vulkan-1.dll":
                continue
            if (imported not in staged and imported not in SYSTEM_DLLS
                    and not imported.startswith(("api-ms-win-", "ext-ms-win-"))):
                missing.setdefault(name, []).append(imported)
    return missing


def pe_machine(data):
    return struct.unpack_from("<H", data, struct.unpack_from("<I", data, 0x3C)[0] + 4)[0]


def file_version(data):
    """The fixed file version of a PE version resource, as a tuple; None without one."""
    at = data.find(struct.pack("<I", 0xFEEF04BD))
    if at < 0:
        return None
    high, low = struct.unpack_from("<II", data, at + 8)
    return (high >> 16, high & 0xFFFF, low >> 16, low & 0xFFFF)


def version_tuple(text):
    parts = tuple(int(part) for part in text.split("."))
    if len(parts) != 4:
        raise ValueError(text)
    return parts


def load_pin(path=PIN):
    pin = json.loads(path.read_text(encoding="utf-8"))
    names = list(pin.get("files", {})) + list(pin.get("crt", {}).get("files", []))
    if (pin.get("version") != 1 or not isinstance(pin.get("files"), dict) or pin.get("server") not in pin["files"]
            or not isinstance(pin.get("crt"), dict) or len({name.lower() for name in names}) != len(names)
            or any(Path(name).name != name or not name.lower().endswith((".exe", ".dll", ".txt")) for name in names)
            or not all(name.lower().endswith(".dll") for name in pin["crt"]["files"])):
        raise SystemExit("Invalid llama runtime pin")
    version_tuple(pin["crt"]["minVersion"])
    return pin


def load_crt(pin, directory):
    """The harvested runtime files, checked against the pin (names, version floor, x64) and their own receipt."""
    directory = Path(directory)
    receipt = json.loads((directory / "crt-receipt.json").read_text(encoding="utf-8-sig"))
    expected = pin["crt"]["files"]
    if receipt.get("version") != 1 or sorted(receipt.get("files", {})) != sorted(expected):
        raise SystemExit("The runtime receipt names other files than the pin")
    present = sorted(entry.name for entry in directory.iterdir() if entry.name != "crt-receipt.json")
    if present != sorted(expected):
        raise SystemExit("The runtime folder holds other files than the pin")
    files, versions = {}, set()
    for name in expected:
        data = (directory / name).read_bytes()
        noted = receipt["files"][name]
        version = file_version(data)
        if (len(data) != noted["bytes"] or sha256(data) != noted["sha256"] or version is None
                or version != version_tuple(noted["version"])):
            raise SystemExit(f"{name} differs from its receipt")
        if version < version_tuple(pin["crt"]["minVersion"]) or pe_machine(data) != 0x8664:
            raise SystemExit(f"{name} is older than the pinned toolset or not x64")
        versions.add(version)
        files[name] = data
    if len(versions) != 1:
        raise SystemExit("The runtime files come from different versions")
    return files, receipt


def fetch(pin, archive=None):
    if archive is None:
        target = Path(tempfile.mkdtemp(prefix="funds-trace-llama-")) / pin["archive"]["name"]
        with urllib.request.urlopen(pin["archive"]["url"], timeout=60) as response, target.open("wb") as stream:
            shutil.copyfileobj(response, stream)
        archive = target
    data = Path(archive).read_bytes()
    if len(data) != pin["archive"]["bytes"] or sha256(data) != pin["archive"]["sha256"]:
        raise SystemExit("The llama.cpp archive differs from its pin")
    return Path(archive)


def stage(out, crt, receipt_path, archive=None, pin_path=PIN):
    pin = load_pin(pin_path)
    runtime, crt_receipt = load_crt(pin, crt)
    out = Path(out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    files = {}
    with zipfile.ZipFile(fetch(pin, archive)) as source:
        members = {Path(info.filename).name: info for info in source.infolist() if not info.is_dir()}
        for name, expected in pin["files"].items():
            if "repo" in expected:  # FundsTrace's own notice for the folder
                data = (ROOT / expected["repo"]).read_bytes()
            elif expected.get("from", name) in members:
                data = source.read(members[expected.get("from", name)])
            else:
                raise SystemExit(f"{name} is not in the archive")
            if len(data) != expected["bytes"] or sha256(data) != expected["sha256"]:
                raise SystemExit(f"{name} differs from its pin")
            files[name] = data
    files.update(runtime)
    if missing := unresolved({name: data for name, data in files.items() if name.lower().endswith((".exe", ".dll"))}):
        raise SystemExit(f"Unresolved imports: {json.dumps(missing)}")
    for name, data in files.items():
        (out / name).write_bytes(data)
    # What was staged: the pinned files by their pin, the runtime by this build's harvest (kept as release evidence).
    receipt = {"version": 1, "pin_sha256": sha256(Path(pin_path).read_bytes()), "archive": pin["archive"]["sha256"],
               "crt": {key: crt_receipt.get(key) for key in ("redist", "folder", "visualStudio", "minVersion")},
               "files": {name: {"bytes": len(data), "sha256": sha256(data),
                                **({"crt": True, "version": crt_receipt["files"][name]["version"]} if name in runtime else {})}
                         for name, data in sorted(files.items())}}
    Path(receipt_path).write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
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
    staging.add_argument("--crt", required=True)
    staging.add_argument("--receipt", required=True)
    staging.add_argument("--archive")
    listing = commands.add_parser("inventory")
    listing.add_argument("archive")
    args = parser.parse_args(argv)
    if args.command == "stage":
        print(stage(args.out, args.crt, args.receipt, args.archive))
    else:
        inventory(args.archive)


if __name__ == "__main__":
    sys.exit(main())
