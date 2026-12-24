"""The 2+1-in-progress dot of the canvas (static/app.js) with a scripted queue, without a server or browser."""
from pathlib import Path
import subprocess


def test_graph_asking_dot():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(["node", "--test", str(root / "tests/graph_asking_dot_harness.mjs")],
                            cwd=root, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
