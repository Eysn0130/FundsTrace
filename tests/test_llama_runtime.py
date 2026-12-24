"""The pinned llama.cpp Windows runtime: pin consistency and the staging checks (synthetic PE files only)."""
import hashlib
import json
from pathlib import Path
import re
import struct
import zipfile

import pytest

from app.services import model_runtime as mr
from scripts import llama_runtime as lr

ROOT = Path(__file__).resolve().parents[1]
PIN = json.loads((ROOT / "desktop" / "llama-runtime.json").read_text(encoding="utf-8"))
CRT = ["msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"]


def test_one_llama_release_is_named_everywhere():
    manifest = json.loads((ROOT / "desktop" / "model-manifest.json").read_text(encoding="utf-8"))
    assert PIN["release"] == mr.BUILD and manifest["runtime"] == f"llama.cpp {mr.BUILD}"
    assert f"/download/{mr.BUILD}/" in PIN["archive"]["url"] and mr.BUILD in PIN["archive"]["name"]
    # The version floor of the app-local Visual C++ runtime belongs to this release's build: re-derive it on upgrade.
    assert mr.BUILD in PIN["crt"]["basis"]
    lr.version_tuple(PIN["crt"]["minVersion"])
    server = PIN["server"]
    for source in ("desktop/host-policy.cjs", "desktop/installer.nsh", "desktop/installer-processes.ps1"):
        assert server in (ROOT / source).read_text(encoding="utf-8"), source


def test_only_the_server_closure_is_installed():
    names = set(PIN["files"]) | set(PIN["crt"]["files"])
    executables = {name for name in names if name.endswith(".exe")}
    assert executables == {PIN["server"]} and PIN["files"][PIN["server"]]["from"] == "llama-server.exe"
    backend = "funds-trace-vulkan.dll"
    assert PIN["files"][backend]["from"] == "ggml-vulkan.dll"
    assert not [name for name in names - {backend} if re.search(r"rpc|vulkan|connect|cuda|sycl|opencl|bench|cli", name)]
    assert lr.unresolved({backend: pe(["vulkan-1.dll"]), PIN["server"]: pe(["vulkan-1.dll"])}) == {
        PIN["server"]: ["vulkan-1.dll"]}
    assert PIN["crt"]["files"] == CRT
    assert {name for name in names if name.startswith("ggml-cpu-")}  # every CPU variant; ggml picks one at run time
    for name, entry in PIN["files"].items():
        assert set(entry) <= {"bytes", "sha256", "from", "repo"} and re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])
        if "repo" in entry:
            data = (ROOT / entry["repo"]).read_bytes()
            assert (len(data), hashlib.sha256(data).hexdigest()) == (entry["bytes"], entry["sha256"]), name


def pe(imports=(), machine=0x8664, version=None):
    """A minimal PE32+ image with an import table (and optionally a fixed file version)."""
    image = bytearray(0x800)
    image[:2] = b"MZ"
    struct.pack_into("<I", image, 0x3C, 0x40)
    image[0x40:0x44] = b"PE\0\0"
    struct.pack_into("<HH", image, 0x44, machine, 1)
    struct.pack_into("<H", image, 0x54, 240)
    optional = 0x58
    struct.pack_into("<H", image, optional, 0x20B)
    names_at = 0x1000 + 20 * (len(imports) + 1)
    struct.pack_into("<II", image, optional + 112 + 8, 0x1000, 20 * (len(imports) + 1))
    struct.pack_into("<IIII", image, optional + 240 + 8, 0x1000, 0x1000, 0x400, 0x400)
    cursor = names_at
    for index, name in enumerate(imports):
        struct.pack_into("<I", image, 0x400 + 20 * index + 12, cursor)
        encoded = name.encode() + b"\0"
        image[0x400 + cursor - 0x1000:0x400 + cursor - 0x1000 + len(encoded)] = encoded
        cursor += len(encoded)
    if version:
        major, minor, build, private = version
        image += struct.pack("<IIII", 0xFEEF04BD, 0x10000, (major << 16) | minor, (build << 16) | private)
    return bytes(image)


@pytest.fixture
def lab(tmp_path):
    files = {"llama-server.exe": pe(["server-impl.dll", "kernel32.dll"]),
             "server-impl.dll": pe(["msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll", "api-ms-win-crt-heap-l1-1-0.dll"]),
             "LICENSE-X": b"licence text", "tool.exe": pe(["kernel32.dll"])}
    archive = tmp_path / "upstream.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        for name, data in files.items():
            bundle.writestr(name, data)
    data = archive.read_bytes()

    def entry(blob, **extra):
        return {"bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest(), **extra}

    pin = {"version": 1, "release": "b1", "server": "ft-server.exe",
           "archive": {"name": "upstream.zip", "url": "https://invalid.example/upstream.zip", **entry(data)},
           "files": {"ft-server.exe": entry(files["llama-server.exe"], **{"from": "llama-server.exe"}),
                     "server-impl.dll": entry(files["server-impl.dll"]),
                     "LICENSE-X.txt": entry(files["LICENSE-X"], **{"from": "LICENSE-X"})},
           "crt": {"files": CRT, "minVersion": "14.50.0.0", "basis": "b1"}}
    (tmp_path / "pin.json").write_text(json.dumps(pin))
    crt = tmp_path / "crt"
    crt.mkdir()
    receipt = {"version": 1, "redist": "14.50.1", "folder": "Microsoft.VC145.CRT", "visualStudio": "18.0",
               "minVersion": "14.50.0.0", "files": {}}
    for name in CRT:
        blob = pe(["kernel32.dll"], version=(14, 50, 35000, 0))
        (crt / name).write_bytes(blob)
        receipt["files"][name] = entry(blob, version="14.50.35000.0")
    (crt / "crt-receipt.json").write_text(json.dumps(receipt))

    class Lab:
        root = tmp_path

        def stage(self):
            return lr.stage(tmp_path / "out", crt, tmp_path / "receipt.json", archive, pin_path=tmp_path / "pin.json")

        def crt_file(self, name, blob, note=True):
            (crt / name).write_bytes(blob)
            if note:
                receipt["files"][name] = dict(entry(blob), version=".".join(map(str, lr.file_version(blob))))
                (crt / "crt-receipt.json").write_text(json.dumps(receipt))
    return Lab()


def test_stage_installs_exactly_the_pin_and_the_harvested_runtime(lab):
    out = lab.stage()
    assert sorted(path.name for path in out.iterdir()) == sorted(["ft-server.exe", "server-impl.dll", "LICENSE-X.txt", *CRT])
    receipt = json.loads((lab.root / "receipt.json").read_text())
    assert {name for name, entry in receipt["files"].items() if entry.get("crt")} == set(CRT)
    assert receipt["crt"]["folder"] == "Microsoft.VC145.CRT"
    assert all(receipt["files"][name]["version"] == "14.50.35000.0" for name in CRT)


@pytest.mark.parametrize("damage,message", [
    (lambda lab: lab.crt_file("vcruntime140.dll", pe(["kernel32.dll"], version=(14, 44, 35211, 0))), "older"),
    (lambda lab: lab.crt_file("vcruntime140.dll", pe(["kernel32.dll"], machine=0x14C, version=(14, 50, 35000, 0))), "x64"),
    (lambda lab: lab.crt_file("vcruntime140.dll", pe(["kernel32.dll"], version=(14, 50, 35000, 0)) + b"x", note=False), "receipt"),
    (lambda lab: (lab.root / "crt" / "extra.dll").write_bytes(b"x"), "other files"),
    (lambda lab: (lab.root / "crt" / "msvcp140.dll").unlink(), "other files"),
])
def test_a_runtime_outside_the_pin_is_refused(lab, damage, message):
    damage(lab)
    with pytest.raises(SystemExit, match=message):
        lab.stage()
    assert not (lab.root / "out").exists() and not (lab.root / "receipt.json").exists()


def test_unresolved_imports_fail_and_the_runtime_is_not_a_system_dll():
    assert not {"msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"} & lr.SYSTEM_DLLS
    files = {"a.exe": pe(["b.dll", "msvcp140.dll", "api-ms-win-crt-heap-l1-1-0.dll", "kernel32.dll"]), "b.dll": pe()}
    assert lr.unresolved(files) == {"a.exe": ["msvcp140.dll"]}
    assert lr.pe_imports(pe(["Kernel32.DLL"])) == ["kernel32.dll"] and lr.pe_imports(b"text") is None


def test_the_candidate_binds_its_runtime_receipt():
    # The receipt is how the packed and installed runtime is checked, so the candidate's manifest and checksum list
    # name it (candidate_recheck then refuses a changed receipt), and the evidence artifact keeps it.
    build = (ROOT / "scripts" / "build-windows.ps1").read_text(encoding="utf-8")
    sums = next(line for line in build.splitlines() if line.lstrip().startswith("foreach ($File in @($NativeManifest"))
    assert "'llama-receipt.json'" in sums
    assert "llamaRuntimeReceiptSha256 = Get-Sha256 (Join-Path $EvidenceRoot 'llama-receipt.json')" in build
    workflow = (ROOT / ".github" / "workflows" / "windows-candidate.yml").read_text(encoding="utf-8")
    assert workflow.count("源码 FundsTrace/build/desktop/llama-receipt.json") == 2  # candidate and evidence artifacts


def test_web_interface_notices_match_the_pinned_release():
    # Every npm package of the compiled web interface keeps its license text in the shipped NOTICE, for this release.
    from scripts import llama_webui_notices as notices

    assert notices.check() > 0
    assert notices.MANIFEST.relative_to(ROOT).as_posix() == "desktop/licenses/llama-webui-packages.json"
