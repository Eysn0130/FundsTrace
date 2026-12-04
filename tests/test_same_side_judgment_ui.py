"""Synthetic same-side dot and 同侧 column (static/app.js) without a server or browser."""
from pathlib import Path
import subprocess


def test_same_side_dot_and_column():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(["node", "--test", str(root / "tests/same_side_judgment_harness.mjs")],
                            cwd=root, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
