"""Minimal, isolated environment for the local canvas Harness test processes."""
import os
from pathlib import Path


def harness_env(home):
    folder = str(Path(home).resolve())
    env = {"PATH": os.environ["PATH"], "HOME": folder, "TMPDIR": folder,
           "FT_HARNESS_STAGE": str(Path(os.environ["FT_HARNESS_STAGE"]).resolve())}
    if os.name == "nt":
        # Node requires SystemRoot on Windows even when the path to node.exe
        # is absolute. Keep profile and temporary writes in this test only.
        system = os.environ["SYSTEMROOT"]
        env.update(SYSTEMROOT=system, WINDIR=system, USERPROFILE=folder, TEMP=folder, TMP=folder)
    return env
