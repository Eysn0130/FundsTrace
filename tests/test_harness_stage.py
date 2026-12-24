"""The Windows Harness stage ships upstream's voice library without the GPL text to speech engine. Synthetic bytes only."""
from hashlib import sha256
import importlib.util
import io
import json
from pathlib import Path
import tarfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("harness_stage", ROOT / "desktop/harness/runtime/stage.py")
stage = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(stage)
SWAP = stage.REPLACED["win32-x64"]


def npm_tree(root, *, version=SWAP["version"], runtime=b"MZ runtime"):
    package = root / SWAP["package"]
    package.mkdir(parents=True)
    (package / "package.json").write_text(json.dumps({"version": version}))
    (package / "onnxruntime.dll").write_bytes(runtime)
    for name in SWAP["files"]:
        (package / name).write_bytes(b"MZ npm espeak-ng")
    (package / "sherpa-onnx.node").write_bytes(b"MZ node")
    return package


@pytest.fixture
def archive(monkeypatch):
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:bz2") as out:
        for name in ("onnxruntime.dll", *SWAP["files"]):
            data = b"MZ runtime" if name == "onnxruntime.dll" else b"MZ upstream " + name.encode()
            entry = tarfile.TarInfo(SWAP["folder"] + name)
            entry.size = len(data)
            out.addfile(entry, io.BytesIO(data))
    data = packed.getvalue()
    monkeypatch.setitem(stage.REPLACED, "win32-x64", {**SWAP, "sha256": sha256(data).hexdigest()})
    return data


def test_only_the_two_voice_libraries_are_replaced(tmp_path, archive):
    package = npm_tree(tmp_path)
    asked = []
    stage.replace_files(tmp_path, "win32-x64", lambda url: asked.append(url) or archive)
    assert asked == [SWAP["source"]]
    assert {path.name: path.read_bytes() for path in package.iterdir() if path.suffix != ".json"} == {
        "onnxruntime.dll": b"MZ runtime", "sherpa-onnx.node": b"MZ node",
        **{name: b"MZ upstream " + name.encode() for name in SWAP["files"]}}


@pytest.mark.parametrize("fault,message", [("bytes", "published digest"), ("version", "another version"),
                                           ("runtime", "another runtime"), ("missing", "nothing to replace")])
def test_a_replacement_that_does_not_fit_stops_the_stage(tmp_path, archive, fault, message):
    package = npm_tree(tmp_path, version="1.13.9" if fault == "version" else SWAP["version"],
                       runtime=b"MZ other" if fault == "runtime" else b"MZ runtime")
    if fault == "missing":
        (package / SWAP["files"][0]).unlink()
    with pytest.raises(ValueError, match=message):
        stage.replace_files(tmp_path, "win32-x64", lambda _url: archive + b"x" * (fault == "bytes"))


@pytest.mark.parametrize("target", ["darwin-arm64", "linux-x64-glibc"])
def test_other_targets_download_nothing(tmp_path, target):
    stage.replace_files(tmp_path, target, lambda _url: pytest.fail("no download"))


def test_the_replacement_is_for_the_locked_version():
    lock = json.loads((ROOT / "desktop/harness/runtime/package-lock.json").read_text())["packages"]
    assert lock[SWAP["package"]]["version"] == SWAP["version"] and SWAP["version"] in SWAP["source"]


@pytest.mark.parametrize("content,refused", [(b"MZ says espeak-ng", True), (b"MZ upstream", False)])
def test_the_speech_engine_never_reaches_a_windows_stage(tmp_path, monkeypatch, content, refused):
    source, dest = tmp_path / "source", tmp_path / "dest"
    dest.mkdir()
    lock = {"packages": {}}

    def package(name, files):
        location = "node_modules/" + name
        folder = source / location
        row = {"name": name, "version": SWAP["version"], "license": "MIT"}
        for path, data in {**files, "package.json": json.dumps(row).encode()}.items():
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_bytes(data)
        lock["packages"][location] = {"version": SWAP["version"], "license": "MIT", "integrity": "sha512-x",
                                      "resolved": "https://registry.npmjs.org/x"}

    package("@deepseek-ai/dsh", {"lib/bin.js": b""})
    package("@deepseek-ai/dsh-web-frontend", {"dist/index.html": b""})
    package("node-addon-require-builtin-x", {"x.node": b"MZ"})
    package("sherpa-onnx-win-x64", {name: content for name in SWAP["files"]})
    monkeypatch.setattr(stage, "LOCK", tmp_path / "lock.json")
    stage.LOCK.write_text(json.dumps(lock))
    if refused:
        with pytest.raises(ValueError, match="text to speech engine"):
            stage.inventory(source, dest, "win32-x64")
        return
    stage.inventory(source, dest, "win32-x64")
    rows = json.loads((dest / "manifest.json").read_text())["packages"]
    assert [name for name, row in rows.items() if "replaced" in row] == [SWAP["package"]]
    assert rows[SWAP["package"]]["replaced"] == {
        "source": SWAP["source"], "sha256": SWAP["sha256"], "files": list(SWAP["files"])}
