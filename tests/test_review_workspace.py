"""The Windows host must create its own private review workspace before copying any files."""
import ctypes
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from app.services import official_review_host as host, review_isolation_win as isolation


def test_create_private_directory_sets_only_the_reviewers_access_at_creation(tmp_path, monkeypatch):
    calls = []

    def descriptor(sddl, revision, result, size):
        calls.append(("descriptor", sddl))
        result._obj.value = 700
        return 1

    def create(path, attributes):
        access = attributes._obj
        assert access.nLength == ctypes.sizeof(isolation.SECURITY_ATTRIBUTES)
        calls.append(("create", Path(path), access.lpSecurityDescriptor, access.bInheritHandle))
        Path(path).mkdir()
        return 1

    api = SimpleNamespace(
        adv=SimpleNamespace(ConvertStringSecurityDescriptorToSecurityDescriptorW=descriptor),
        k32=SimpleNamespace(CreateDirectoryW=create, LocalFree=lambda value: calls.append(("free", value.value))),
    )
    monkeypatch.setattr(isolation, "_api", lambda: api)
    monkeypatch.setattr(isolation, "_own_user_sid", lambda: "S-1-5-21-41-42-43-123")
    directory = isolation.private_workspace(tmp_path)
    assert directory.parent == tmp_path and directory.is_dir()
    assert calls == [("descriptor", "D:P(A;OICI;FA;;;S-1-5-21-41-42-43-123)"),
                     ("create", directory, 700, 0), ("free", 700)]
    # Never reuse a directory, even if it appears to be writable.
    (directory / "existing").write_bytes(b"original")
    with pytest.raises(FileExistsError):
        isolation.private_workspace(tmp_path)
    assert calls[-1] == ("free", 700)
    assert (directory / "existing").read_bytes() == b"original"


def test_workspace_failure_refuses_before_copy_or_send_and_clears_previous_facts(monkeypatch, tmp_path):
    driver = host.ReviewHost(tmp_path, tmp_path / "node", tmp_path)
    driver._container = isolation.Container()
    driver.facts = {"previous": True}
    monkeypatch.setattr(driver, "_verified", lambda: tmp_path / "cli")
    attempts = []

    def refuse(parent):
        attempts.append(parent)
        assert not list(parent.iterdir())
        raise PermissionError("SYN-private-path")

    monkeypatch.setattr(isolation, "private_workspace", refuse)
    monkeypatch.setattr(host.shutil, "copyfile", lambda *_: pytest.fail("copied into an unverified directory"))
    monkeypatch.setattr(driver, "_contained", lambda *_: pytest.fail("ran with inherited permissions"))
    with pytest.raises(host.ReviewEnded) as stopped:
        driver.run("SYN", protocol=host.wire.CHAT, gate_port=12345, client_key="SYN", page_choices={},
                   before_request=lambda: pytest.fail("started the model"))
    assert stopped.value.stage == host.UNAVAILABLE
    assert driver.facts == {"stopped": "container_access"}
    assert len(attempts) == 1 and not attempts[0].exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows mandatory labels")
def test_ordinary_windows_account_can_label_the_workspace_and_its_files(tmp_path):
    directory = isolation.private_workspace(tmp_path)
    child = directory / "support"
    child.mkdir()
    target = child / "file"
    target.write_bytes(b"SYN")
    for path in (directory, child, target):
        isolation._label_low(str(path), path.is_dir())
    assert target.read_bytes() == b"SYN"
    with pytest.raises(FileExistsError):
        isolation.private_workspace(tmp_path)


@pytest.mark.parametrize("cancel", [False, True])
def test_session_files_longer_than_windows_default_are_retired_on_every_exit(monkeypatch, tmp_path, cancel):
    driver = host.ReviewHost(tmp_path, tmp_path / "node", tmp_path)
    driver._container = isolation.Container()
    if sys.platform != "win32":
        def private(parent):
            directory = parent / "r"
            directory.mkdir()
            return directory
        monkeypatch.setattr(isolation, "private_workspace", private)

    created = []

    def finish():
        with driver._workspace() as workspace:
            assert workspace.name == "r" and workspace.parent.parent == Path(host.gettempdir()).resolve()
            assert workspace.as_uri().startswith("file:///")
            created.append(workspace.parent)
            # The first ordinary desktop reached a 285-character session
            # file despite a short host directory. Exercise a deeper tree too.
            for length in (285, 340):
                directory = workspace
                while len(str(directory)) + 40 < length:
                    directory /= "subdirectory"
                filename = directory / ("s" * max(1, length - len(str(directory)) - 1))
                assert len(str(filename)) >= length
                target = Path(host._long(filename))
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"synthetic")
            if cancel:
                raise host.ReviewEnded("review_interrupted")
            return 26

    for _ in range(2):
        if cancel:
            with pytest.raises(host.ReviewEnded) as stopped:
                finish()
            assert stopped.value.stage == "review_interrupted"
        else:
            assert finish() == 26
        assert not created[-1].exists()
    assert len(set(created)) == 2


def test_a_cleanup_failure_rejects_a_successful_response(monkeypatch, tmp_path):
    driver = host.ReviewHost(tmp_path, tmp_path / "node", tmp_path)
    driver._container = isolation.Container()
    monkeypatch.setattr(driver, "_verified", lambda: tmp_path / "cli")
    monkeypatch.setattr(host.runtime, "PROFILE_FILES", {})
    monkeypatch.setattr(isolation, "private_workspace", lambda directory: directory)
    monkeypatch.setattr(driver, "_contained", lambda *_: SimpleNamespace(returncode=0, stdout=b"{}"))
    cleanup = host.TemporaryDirectory.cleanup

    def failed_cleanup(self):
        cleanup(self)
        raise OSError("SYN-sensitive-filename")

    monkeypatch.setattr(host.TemporaryDirectory, "cleanup", failed_cleanup)
    with pytest.raises(host.ReviewEnded) as stopped:
        driver.run("SYN", protocol=host.wire.CHAT, gate_port=12345, client_key="SYN", page_choices={},
                   before_request=None)
    assert stopped.value.stage == host.UNAVAILABLE and "SYN" not in str(stopped.value)
    assert driver.facts == {"stopped": "workspace_cleanup"}
