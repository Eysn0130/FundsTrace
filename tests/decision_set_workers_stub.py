"""`decision_set_run` with stand-ins for the program and for a case's own steps, for tests of `--workers`. Synthetic only.

Run as a script; the worker processes import this file again, so they hold the same stand-ins. A case named "bad"
fails, one named "dies" ends its process, and one named "slow…" waits until the file `go` lies beside the set.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import decision_set_run as runner  # noqa: E402
import decision_set_workers as workers  # noqa: E402


def case(client, app, question, folder, recorder, timeout):
    name = question["id"]
    (folder / f"begun-{os.getpid()}").touch()
    while name.startswith("slow") and not (folder.parents[1] / "go").exists():
        time.sleep(0.02)
    if name == "bad":
        raise RuntimeError("synthetic")
    if name == "dies":
        os._exit(1)
    answer = {"asked": True, "path": "review", "joined": [name], "routes": []}
    return answer, {"looks": [{}], "reviews": [{}], "review_path": {"accepts": False, "reasons": [], "said_no": True}}, answer


@contextmanager
def opened(args, runtime):
    yield None, None, runtime


class Recorder:
    first_requests = readings = plans = looks = reviews = gates = ()
    __enter__ = lambda self: self
    __exit__ = lambda *_: None


def prepare(args, whole=True):
    from app.services import model_runtime
    ready = {"state": "ready", "review": {"state": "ready"}}
    model_runtime.from_bootstrap = lambda config: SimpleNamespace(
        status=lambda: ready, facts=lambda: {"backend": "cpu"}, _reason=lambda: None, close=lambda: None)
    workers.shared = lambda config, leases, info: model_runtime.from_bootstrap(config)


runner.KINDS["number"], runner._opened, runner._prepare, runner.Recorder = case, opened, prepare, Recorder
runner._drain = lambda *_: None

if __name__ == "__main__":
    runner.main()
