import hashlib
import os
import stat

import pytest

from app import originals
from app.services import imports
from app.services.knowledge import materials


def writable(path):
    return bool(path.stat().st_mode & stat.S_IWUSR)


def test_an_original_is_read_only_until_the_app_takes_it_away(tmp_path):
    kept = tmp_path / "folder" / "original"
    kept.parent.mkdir()
    kept.write_bytes(b"synthetic")
    originals.keep(kept)
    assert not writable(kept)
    originals.release(kept)
    assert writable(kept)
    originals.keep(kept)
    originals.remove_tree(kept.parent)
    assert not kept.parent.exists()


def test_a_link_is_never_followed(tmp_path):
    elsewhere, link = tmp_path / "elsewhere", tmp_path / "link"
    elsewhere.write_bytes(b"synthetic")
    originals.keep(elsewhere)
    try:
        link.symlink_to(elsewhere)
    except OSError:
        pytest.skip("no links here")
    originals.release(link)
    originals.release(tmp_path / "absent")
    assert not writable(elsewhere)


def test_knowledge_originals_are_read_only_and_a_change_is_noticed(tmp_path):
    data = "合成材料".encode()
    sha = hashlib.sha256(data).hexdigest()
    materials.save_original(tmp_path, sha, data)
    kept = tmp_path / "originals" / sha
    assert not writable(kept)
    assert materials.read_original(tmp_path, {"sha256": sha}) == data
    originals.release(kept)
    kept.write_bytes(b"changed another way")
    with pytest.raises(materials.SourceUnavailable):
        materials.read_original(tmp_path, {"sha256": sha})


def test_uploads_of_an_earlier_start_are_marked_too(tmp_path, monkeypatch):
    monkeypatch.setattr(imports.db, "DATA_DIR", tmp_path)
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    kept, photo = uploads / ("a" * 32 + ".csv"), uploads / "photo.png"
    kept.write_bytes(b"synthetic")
    photo.write_bytes(b"synthetic")
    imports._keep_uploads()
    assert not writable(kept) and writable(photo)
    assert os.listdir(uploads) and kept.read_bytes() == b"synthetic"


def test_a_damaged_read_only_original_is_replaced_and_marked_again(tmp_path, monkeypatch):
    sha = hashlib.sha256(b"SYN").hexdigest()
    materials.save_original(tmp_path, sha, b"SYN")
    kept = tmp_path / "originals" / sha
    originals.release(kept)
    kept.write_bytes(b"damaged")
    originals.keep(kept)
    replace = os.replace

    def windows(source, target):
        assert os.stat(target).st_mode & stat.S_IWUSR, "Windows refuses to replace a read-only file"
        replace(source, target)

    monkeypatch.setattr(os, "replace", windows)
    materials.save_original(tmp_path, sha, b"SYN")
    assert kept.read_bytes() == b"SYN" and not kept.stat().st_mode & stat.S_IWUSR
