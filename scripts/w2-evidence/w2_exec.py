"""Runs one command described by a JSON file, with its output in a log; used under the normal-user token.

    python w2_exec.py <spec.json>     spec: {"argv": [...], "cwd": "...", "env": {...}, "log": "...", "whoami": "..."}

The launcher passes only this file's path, so every non-ASCII path travels as UTF-8 JSON.
"""
import json
import os
import subprocess
import sys

spec = json.loads(open(sys.argv[1], encoding="utf-8").read())
if spec.get("whoami"):
    with open(spec["whoami"], "wb") as out:
        subprocess.run(["whoami", "/groups", "/fo", "csv"], stdout=out, stderr=subprocess.STDOUT)
with open(spec["log"], "wb") as log:
    done = subprocess.run(spec["argv"], cwd=spec.get("cwd"), env={**os.environ, **spec.get("env", {}),
                          "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}, stdout=log, stderr=subprocess.STDOUT)
sys.exit(done.returncode)
