"""Synthetic yellow dot of an undecided direction (static/app.js) without a server or browser."""
from pathlib import Path
import subprocess


def test_direction_question_dot():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(["node", "--test", str(root / "tests/direction_question_dot_harness.mjs")],
                            cwd=root, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
