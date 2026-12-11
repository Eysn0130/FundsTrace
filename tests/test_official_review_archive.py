"""The packaged review tree: one archive, unpacked below the user's folder and checked in full before a review."""
import io
import os
from pathlib import Path
import sys
import tarfile
import time

import pytest

from app.services import desktop_model_trial as models, official_review_host as host
from app.services import official_review_runtime as runtime, official_review_wire as wire
from app.services.official_review_gateway import OfficialReviewProvider
import test_official_review_mcp as gate

ROOT = Path(__file__).resolve().parents[1]
REVIEW = ROOT / "desktop/review-runtime"
FILES, NODE = os.environ.get("FUNDS_TRACE_REVIEW_FILES"), os.environ.get("FUNDS_TRACE_REVIEW_NODE")
installed = pytest.mark.skipif(not (FILES and NODE) or sys.platform not in ("darwin", "win32"),
                               reason="needs the reviewed Harness installation")


@pytest.fixture(autouse=True)
def switched_on(monkeypatch):
    monkeypatch.setattr(host, "WINDOWS_REVIEW", True)


@pytest.fixture
def any_platform(monkeypatch):
    """The unpacking and checking logic on any platform the tests run on, Linux included.

    The review runs only on macOS and Windows; here it is treated as switched on for a
    supported target, and the container is replaced by a recorder (see `_host`).
    """
    monkeypatch.setattr(runtime, "target", lambda: "win32-x64")
    monkeypatch.setattr(host.ReviewHost, "_switched_on", lambda self: not self._cancelled)


def _pack(archive, files):
    """The archive as the build makes it: files/, profile/ and the support files at its root."""
    with tarfile.open(archive, "w") as tar:
        tar.add(files, arcname="files")
        tar.add(REVIEW / "profile", arcname="profile")
        for name in runtime.SUPPORT_FILES:
            tar.add(REVIEW / name, arcname=name)
    return archive


def _small_archive(archive):
    """A stand-in tree for the checks that do not need the real Harness files."""
    with tarfile.open(archive, "w") as tar:
        for name in ("files/manifest.json", "profile/package.json", "relay.mjs"):
            data = b"{}"
            member = tarfile.TarInfo(name)
            member.size = len(data)
            tar.addfile(member, io.BytesIO(data))
    return archive


class _Container:
    """Records the container preparations, in place of the Windows container these stand-in trees cannot pass."""

    def __init__(self):
        self.prepared = []

    def prepare(self, readable, node):
        self.prepared.append(readable[0])

    def cancel(self):
        pass


def _host(tmp_path, archive):
    review_host = host.create_review_host({"archive": str(archive), "unpackRoot": str(tmp_path / "r"),
                                           "node": str(tmp_path / "node")})
    review_host._container = _Container()
    return review_host


def test_folder_name_follows_the_receipts():
    name = runtime.target() if runtime.target() in runtime.RECEIPTS else "win32-x64"
    identity = runtime.archive_id(name)
    assert len(identity) == 8 and int(identity, 16) >= 0
    assert runtime.archive_id("win32-x64") != runtime.archive_id("darwin-arm64")
    # A changed profile is a different tree and so a different folder.
    original = dict(runtime.PROFILE_FILES)
    try:
        runtime.PROFILE_FILES["package.json"] = "0" * 64
        assert runtime.archive_id(name) != identity
    finally:
        runtime.PROFILE_FILES.clear()
        runtime.PROFILE_FILES.update(original)


def test_unpack_takes_regular_files_and_folders_only(tmp_path):
    archive = tmp_path / "linked.tar"
    with tarfile.open(archive, "w") as tar:
        link = tarfile.TarInfo("files/link")
        link.type, link.linkname = tarfile.SYMTYPE, "manifest.json"
        tar.addfile(link)
    with pytest.raises(models.ProviderError):
        runtime.unpack(archive, tmp_path / "out")

    assert runtime.unpack(_small_archive(tmp_path / "small.tar"), tmp_path / "ok") is True
    assert (tmp_path / "ok/files/manifest.json").read_bytes() == b"{}"
    assert runtime.unpack(tmp_path / "small.tar", tmp_path / "cancelled", lambda: True) is False


def test_prepare_unpacks_once_and_checks_every_time(any_platform, tmp_path, monkeypatch):
    checked = []
    monkeypatch.setattr(runtime, "verify", lambda files, node, profile: checked.append(files) or files / "cli")
    review_host = _host(tmp_path, _small_archive(tmp_path / "review.tar"))
    stale = tmp_path / "r" / "v-00000000"
    stale.mkdir(parents=True)
    (tmp_path / "r" / "v-00000000.ok").write_bytes(b"")

    assert review_host.available() is None
    review_host.prepare()
    folder = review_host._files.parent
    assert review_host.prepared["unpacked"] is True and review_host._cli == folder / "files" / "cli"
    assert folder.with_name(folder.name + ".ok").is_file()
    # Earlier trees and their markers are gone: one tree per release.
    assert sorted(entry.name for entry in (tmp_path / "r").iterdir()) == [folder.name, folder.name + ".ok"]

    review_host.prepare()
    assert review_host.prepared["unpacked"] is False and len(checked) == 2
    # The container was prepared once, for the new folder; a check of the same tree does not repeat it.
    assert review_host._container.prepared == [str((folder / "files").absolute())]


def test_a_tree_that_fails_its_check_is_unpacked_again(any_platform, tmp_path, monkeypatch):
    results = iter([False, True])

    def verify(files, node, profile):
        if not next(results):
            raise models.ProviderError("official review installation invalid")
        return files / "cli"

    monkeypatch.setattr(runtime, "verify", verify)
    review_host = _host(tmp_path, _small_archive(tmp_path / "review.tar"))
    review_host.prepare()
    assert review_host.available() is None and review_host._cli is not None
    # The failure count starts again after a success, and the new tree was prepared for the container.
    assert review_host._failures == 0 and len(review_host._container.prepared) == 1


def test_two_failures_in_a_row_are_latched(any_platform, tmp_path, monkeypatch):
    def verify(*_args):
        raise models.ProviderError("official review installation invalid")

    monkeypatch.setattr(runtime, "verify", verify)
    review_host = _host(tmp_path, _small_archive(tmp_path / "review.tar"))
    review_host.prepare()
    assert review_host.prepared == {"failed": "verify_failed"}
    assert review_host.available() == host.UNAVAILABLE
    # A review never runs on an unchecked tree.
    with pytest.raises(host.ReviewEnded):
        review_host._verified()
    assert not any(entry.name.endswith(".ok") for entry in (tmp_path / "r").iterdir())


def test_a_tree_too_deep_for_windows_paths_is_not_unpacked(any_platform, tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "MAX_PATH", len(str(tmp_path)))
    review_host = _host(tmp_path, _small_archive(tmp_path / "review.tar"))
    review_host.prepare()
    assert review_host.prepared == {"failed": "path_too_long"}
    assert review_host.available() == host.UNAVAILABLE


def test_nothing_is_unpacked_while_the_review_is_switched_off(tmp_path, monkeypatch):
    monkeypatch.setattr(host, "WINDOWS_REVIEW", False)
    monkeypatch.setattr(host.sys, "platform", "win32")
    review_host = _host(tmp_path, _small_archive(tmp_path / "review.tar"))
    assert review_host.available() == host.UNAVAILABLE
    review_host.prepare()
    assert review_host.prepared is None and not (tmp_path / "r").exists()


def test_cancel_during_unpack_leaves_no_marked_tree(any_platform, tmp_path, monkeypatch):
    review_host = _host(tmp_path, _small_archive(tmp_path / "review.tar"))
    monkeypatch.setattr(runtime, "unpack", lambda archive, folder, cancelled: review_host.cancel() or not cancelled())
    review_host.prepare()
    assert review_host.prepared == {"failed": "cancelled"}
    assert not (tmp_path / "r").exists() or not any((tmp_path / "r").iterdir())


def test_without_its_archive_the_review_is_unavailable(any_platform, tmp_path):
    assert _host(tmp_path, tmp_path / "missing.tar").available() == host.UNAVAILABLE


@pytest.mark.parametrize("content", [b"", b"not a tar archive"])
def test_a_damaged_archive_is_latched_without_raising(any_platform, tmp_path, content):
    archive = tmp_path / "review.tar"
    archive.write_bytes(content)
    review_host = _host(tmp_path, archive)
    review_host.prepare()
    assert review_host.prepared == {"failed": "unpack_failed"}
    assert review_host.available() == host.UNAVAILABLE
    with pytest.raises(host.ReviewEnded):
        review_host._verified()


def test_a_member_outside_the_folder_is_refused_and_leaves_nothing(any_platform, tmp_path):
    archive = tmp_path / "review.tar"
    with tarfile.open(archive, "w") as tar:
        member = tarfile.TarInfo("../escape.txt")
        member.size = 1
        tar.addfile(member, io.BytesIO(b"x"))
    review_host = _host(tmp_path, archive)
    review_host.prepare()
    assert review_host.prepared == {"failed": "unpack_failed"}
    # `../escape.txt` from inside `r/v-<id>` would land in `r`: nothing is there, not even the half-made folder.
    assert list((tmp_path / "r").iterdir()) == []


def test_a_full_disk_and_an_unsupported_target_are_latched_at_once(any_platform, tmp_path, monkeypatch):
    archive = _small_archive(tmp_path / "review.tar")
    monkeypatch.setattr(host.shutil, "disk_usage", lambda path: type("Usage", (), {"free": 0})())
    review_host = _host(tmp_path, archive)
    review_host.prepare()
    assert review_host.prepared == {"failed": "disk_full"}

    monkeypatch.setattr(runtime, "target", lambda: "linux-x64")
    review_host = _host(tmp_path, archive)
    assert review_host.available() == host.UNAVAILABLE
    review_host.prepare()
    assert review_host.prepared == {"failed": "unsupported"}


def test_a_container_that_cannot_be_prepared_is_latched_with_its_facts(any_platform, tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "verify", lambda files, node, profile: files / "cli")
    review_host = _host(tmp_path, _small_archive(tmp_path / "review.tar"))

    def refuse(readable, node):
        raise host.isolation.Unavailable("crash_reports_not_excluded", {"crash_reports_excluded": False})

    review_host._container.prepare = refuse
    review_host.prepare()
    assert review_host.prepared == {"failed": "crash_reports_not_excluded"}
    assert review_host.facts == {"crash_reports_excluded": False, "stopped": "crash_reports_not_excluded"}


def test_a_new_host_on_a_marked_tree_prepares_the_container_once_and_clears_older_trees(any_platform, tmp_path,
                                                                                       monkeypatch):
    monkeypatch.setattr(runtime, "verify", lambda files, node, profile: files / "cli")
    archive = _small_archive(tmp_path / "review.tar")
    _host(tmp_path, archive).prepare()
    (tmp_path / "r" / "v-00000000").mkdir()
    review_host = _host(tmp_path, archive)
    review_host.prepare()
    review_host.prepare()
    assert review_host.prepared["unpacked"] is False and len(review_host._container.prepared) == 1
    assert not (tmp_path / "r" / "v-00000000").exists()


def test_a_changed_profile_sends_the_next_review_back_to_prepare(any_platform, tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "verify", lambda files, node, profile: files / "cli")
    review_host = _host(tmp_path, _small_archive(tmp_path / "review.tar"))
    review_host.prepare()

    def changed(profile):
        raise models.ProviderError("official review installation invalid")

    monkeypatch.setattr(runtime, "verify_profile", changed)
    with pytest.raises(host.ReviewEnded):
        review_host._verified()
    assert review_host._cli is None


def test_the_path_limit_admits_its_own_length(any_platform, tmp_path, monkeypatch):
    archive = _small_archive(tmp_path / "review.tar")
    monkeypatch.setattr(runtime, "verify", lambda files, node, profile: files / "cli")
    review_host = _host(tmp_path, archive)
    folder = review_host._files.parent
    monkeypatch.setattr(runtime, "MAX_PATH", len(str(folder)) + 1 + runtime.deepest_entry(archive))
    review_host.prepare()
    assert review_host.prepared["unpacked"] is True



def test_an_unforeseen_error_is_latched_and_never_raised(any_platform, tmp_path, monkeypatch):
    def refuse(root, keep):
        raise PermissionError("denied")

    monkeypatch.setattr(host, "_remove_trees", refuse)
    review_host = _host(tmp_path, _small_archive(tmp_path / "review.tar"))
    review_host.prepare()
    assert review_host.prepared == {"failed": "prepare_failed"}
    assert review_host.available() == host.UNAVAILABLE


@installed
def test_a_review_runs_on_the_unpacked_tree(tmp_path):
    files = Path(FILES)
    archive = _pack(tmp_path / "review-runtime.tar", files)
    review_host = host.create_review_host({"archive": str(archive), "unpackRoot": str(tmp_path / "用户 r"),
                                           "node": NODE})
    # The first review prepares the tree by itself: a review never runs on an unchecked tree.
    assert review_host.available() is None and review_host.prepared is None

    source = gate.Source(gate.ROWS)
    with gate._model([gate.says(gate.ANSWER)], 0.5) as (port, _seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, review_host, wire.CHAT)
        answer = provider.review_counterparty(gate.PROMPT, gate.ONE_PAGE, source.read, lambda: None, gate.BINDING)
    assert answer == gate.ANSWER, provider.last_review_stage
    assert review_host.prepared.get("unpacked") is True, review_host.prepared

    # The next lease checks the same tree again without unpacking it.
    started = time.monotonic()
    review_host.prepare()
    assert review_host.prepared["unpacked"] is False and review_host.available() is None
    assert time.monotonic() - started < 60
