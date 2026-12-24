"""Every amount of a small canvas stays readable in the middle of its relation."""
from pathlib import Path
import subprocess


def test_graph_small_amounts_behavior():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(["node", "--test", str(root / "tests/graph_small_amounts_harness.mjs")],
                            cwd=root, capture_output=True, text=True, timeout=45)
    assert result.returncode == 0, result.stdout + result.stderr
