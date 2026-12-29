"""Give a synthetic case separate interpreter lifetimes for write, reopen and withdrawal."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from . import synthetic


def run(module, phases):
    """No persistent path or real case can be selected by the command line."""
    if not __debug__:
        raise RuntimeError("simulation needs assertions")
    synthetic.SCRATCH.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=synthetic.SCRATCH) as name:
        folder = Path(name)
        saved = {}
        for phase in phases:
            print(module, phase, file=sys.stderr, flush=True)
            handoff = json.dumps(saved, ensure_ascii=False, separators=(",", ":")).encode()
            child = [sys.executable, "-B", "-m", "research.cloud_2p1."+module, phase]
            env = dict(os.environ, TMPDIR=name, FUND_DATA_DIR=str(folder/"data"), MPLCONFIGDIR=str(folder/"mpl"),
                       PYTHONDONTWRITEBYTECODE="1", OPENBLAS_NUM_THREADS="1")
            raw = subprocess.check_output(child, input=handoff, env=env, timeout=2400)
            observed = json.loads(raw)
            if set(observed) & set(saved):
                raise ValueError("attempt to replace prior evidence")
            saved.update(observed)
        return saved


def main(module, workers, judge):
    if len(sys.argv) == 1:
        print(json.dumps(judge(run(module, workers)), ensure_ascii=False, indent=2))
        return
    # Workers use only the ephemeral research directory created by the parent.
    folder = Path(os.environ["TMPDIR"]).resolve()
    if len(sys.argv) != 2 or sys.argv[1] not in workers or folder.parent != synthetic.SCRATCH or not folder.name.startswith("tmp"):
        raise ValueError("private worker")
    saved = json.load(sys.stdin)
    now = workers[sys.argv[1]](folder, saved)
    print(json.dumps(now, ensure_ascii=False))
