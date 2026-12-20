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
