"""The window of the pairs nobody is asked about, without a server or browser."""
from pathlib import Path
import subprocess


def test_possible_pairs_window():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(["node", "--test", str(root / "tests/possible_pairs_harness.mjs")],
                            cwd=root, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
