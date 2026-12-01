"""Synthetic same-pair judgment queue (ticket P0-2) without a server or browser."""
from pathlib import Path
import subprocess


def test_mirror_judgment_restraint():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(["node", "--test", str(root / "tests/mirror_judgment_harness.mjs")],
                            cwd=root, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
