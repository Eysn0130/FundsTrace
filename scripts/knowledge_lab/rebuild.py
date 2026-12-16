"""Rehearse the pinned upstream build without replacing a binary or opening any existing KB."""
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import runtime as rt
import upstream

rt.check_target()
old = rt.digest(rt.WK)
report = {"id": "rebuild", "original": old, **upstream.check_inputs()}
started = time.monotonic()
subprocess.run(["cmd.exe", "/d", "/c", "lab\\build.cmd", "check"], cwd=rt.ROOT, check=True)
rebuilt = rt.ROOT / "scratch/rebuilt.exe"
report.update(seconds=round(time.monotonic()-started, 1), rebuilt=rt.digest(rebuilt),
              unchanged=rt.digest(rt.WK) == old, identical=rt.digest(rebuilt) == old)
rt.write(rt.ROOT / "logs/rebuild.json", report)
print("Unchanged", report["unchanged"], "identical", report["identical"], "seconds", report["seconds"], flush=True)
if not report["unchanged"] or not report["identical"]:
    raise RuntimeError("Inspect the toolchain and build metadata; the active executable was not replaced")
