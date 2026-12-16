"""scripts/runtime_archive.py: what the build refuses, and archives the review host can unpack."""
import hashlib
import json
import os
import shutil
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import runtime_archive as ra  # noqa: E402
from app.services import official_review_runtime  # noqa: E402


def _tree(root, files):
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


@pytest.fixture
def trees(tmp_path):
    harness = _tree(tmp_path / "harness", {"manifest.json": b'{"files":{}}', "node_modules/a/index.js": b"a",
                                           "node_modules/b/lib/x.js": b"bb"})
    review = _tree(tmp_path / "review", {"files/manifest.json": b"{}", "files/node_modules/a/index.js": b"a",
                                         "profile/config.yaml": b"p", "relay.mjs": b"r", "realpath.mjs": b"q",
                                         ra.REVIEW_NODE: b"node"})
    return harness, review, tmp_path / "out"


def test_receipt_names_each_archive_and_the_review_node_stays_out(trees):
    harness, review, out = trees
    ra.main([str(out), "--harness", str(harness), "--review", str(review)])
    receipts = json.loads((out / "runtime-archives.json").read_text(encoding="utf-8"))
    assert receipts["harness"]["id"] == hashlib.sha256((harness / "manifest.json").read_bytes()).hexdigest()[:8]
    assert receipts["review"]["id"] == official_review_runtime.archive_id("win32-x64")
    for kind, source in (("harness", harness), ("review", review)):
        receipt = receipts[kind]
        archive = out / receipt["archive"]
        assert receipt["sha256"] == hashlib.sha256(archive.read_bytes()).hexdigest()
        with tarfile.open(archive) as tar:
            members = tar.getmembers()
        # Regular files only, sorted, no owner or time: the same tree gives the same bytes.
        assert all(m.isfile() and m.uid == 0 and m.mtime == 0 for m in members)
        names = [m.name for m in members]
        assert names == sorted(names) and len(names) == receipt["entries"]
        assert receipt["deepest"] == max(map(len, names))
        assert receipt["bytes"] == sum(m.size for m in members)
    with tarfile.open(out / "review-runtime.tar") as tar:
        assert ra.REVIEW_NODE not in tar.getnames()
    first = (out / "harness-runtime.tar").read_bytes()
    ra.main([str(out), "--harness", str(harness), "--review", str(review)])
    assert (out / "harness-runtime.tar").read_bytes() == first


def test_the_review_host_unpacks_the_review_archive(trees):
    harness, review, out = trees
    ra.main([str(out), "--harness", str(harness), "--review", str(review)])
    folder = out / "v-unpacked"
    assert official_review_runtime.unpack(out / "review-runtime.tar", folder)
    unpacked = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())
    assert unpacked == sorted(n for n in ra._files(review) if n != ra.REVIEW_NODE)
    assert official_review_runtime.deepest_entry(out / "review-runtime.tar") == max(map(len, unpacked))


def test_hard_linked_files_go_in_with_their_data(trees):
    harness, _, out = trees
    try:
        os.link(harness / "node_modules" / "b" / "lib" / "x.js", harness / "node_modules" / "b" / "lib" / "y.js")
    except OSError:
        pytest.skip("hard links not permitted")
    receipt, _ = ra.pack(harness, out.with_suffix(".tar"), "harness")
    with tarfile.open(out.with_suffix(".tar")) as tar:
        x, y = tar.getmember("node_modules/b/lib/x.js"), tar.getmember("node_modules/b/lib/y.js")
        assert x.isfile() and y.isfile() and x.size == y.size == 2
        assert tar.extractfile(y).read() == b"bb"
    assert receipt["bytes"] == sum((harness / n).stat().st_size for n in ra._files(harness))


@pytest.mark.skipif(shutil.which("tar") is None, reason="no tar program")
def test_the_build_unpacks_once_with_tar_and_compares(trees):
    harness, review, out = trees
    ra.main([str(out), "--harness", str(harness), "--review", str(review), "--tar", shutil.which("tar")])
    # The tree changes after packing: the comparison catches it.
    (harness / "node_modules" / "a" / "index.js").write_bytes(b"changed")
    with pytest.raises(ra.ArchiveError):
        ra.check(shutil.which("tar"), out / "harness-runtime.tar", harness, ra._files(harness))


@pytest.mark.parametrize("case", ["link", "non_ascii", "too_deep", "empty"])
def test_the_build_refuses_trees_the_app_could_not_unpack(trees, case):
    harness, review, out = trees
    if case == "link":
        if not hasattr(os, "symlink"):
            pytest.skip("no symlinks")
        try:
            os.symlink(harness / "manifest.json", harness / "node_modules" / "link.js")
        except OSError:
            pytest.skip("symlinks not permitted")
    elif case == "non_ascii":
        _tree(harness, {"node_modules/名/index.js": b"x"})
    elif case == "too_deep":
        _tree(harness, {"node_modules/" + "d" * (ra.DEEPEST["harness"]) + ".js": b"x"})
    else:
        shutil.rmtree(harness)
        harness.mkdir()
    with pytest.raises(ra.ArchiveError):
        ra.pack(harness, out.with_suffix(".tar"), "harness")
