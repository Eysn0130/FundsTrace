"""Temporary folders of the data service keep the access the app's folder gives (desktop/agent-guard)."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import pytest

import desktop_backend


@pytest.mark.skipif(os.name == "nt", reason="other systems")
def test_other_systems_keep_private_folders():
    before = os.mkdir
    desktop_backend.inherit_folder_access()
    assert os.mkdir is before


@pytest.mark.skipif(os.name != "nt", reason="Windows access lists")
def test_a_private_folder_takes_the_list_of_its_parent(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "mkdir", os.mkdir)
    everyone = "*S-1-1-0"
    subprocess.run(["icacls", str(tmp_path), "/inheritance:r", "/grant", f"{everyone}:(OI)(CI)F"], check=True, capture_output=True)
    desktop_backend.inherit_folder_access()
    made = [Path(tempfile.mkdtemp(dir=tmp_path)), tmp_path / "a" / "b"]
    made[1].mkdir(parents=True, mode=0o700)
    for folder in made:
        listed = subprocess.run(["icacls", str(folder)], check=True, capture_output=True, text=True, errors="replace").stdout
        entries = [line for line in listed.replace(str(folder), "").splitlines() if ":(" in line]
        assert entries and all("(I)" in line for line in entries), (sys.version, listed)
