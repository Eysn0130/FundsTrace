"""Opt-in in-process composition root. One disposable synthetic application per interpreter."""
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import re
import sys
import tempfile

from .engine import PRIVATE, require

RUNS = PRIVATE / "runs"
MARKER = "fundstrace/0.2.1 controlled cloud synthetic only\n"


def create():
    require(PRIVATE.is_dir() and PRIVATE.resolve() == PRIVATE, "private scratch required")
    RUNS.mkdir(exist_ok=True, mode=0o700)
    require(RUNS.resolve() == RUNS, "unsafe root")
    folder = Path(tempfile.mkdtemp(dir=RUNS, prefix="isolated-"))
    with (folder / "scope").open("x") as fp:
        fp.write(MARKER)
    return folder


def check(folder):
    require(folder.parent == RUNS and re.fullmatch(r"isolated-[a-z0-9_]{8}", folder.name)
            and folder.is_dir() and folder.resolve() == folder and folder.stat().st_uid == os.getuid()
            and not folder.stat().st_mode & 0o077, "controlled application required")
    require(all(not (folder / name).is_symlink() for name in ("scope", "data", "data/fund.duckdb", "mpl"))
            and (folder / "scope").read_text() == MARKER, "untrusted store")


def controlled():
    from app import db
    root = Path(db.DATA_DIR)
    check(root.parent)
    require(root == root.parent / "data" and root.resolve() == root, "research store only")


@contextmanager
def application(folder, *, policy="columns"):
    """Deliberately has no listener, remote URL, arbitrary data directory or production opt-in."""
    check(folder)
    require(__debug__ and "app.db" not in sys.modules and "app.main" not in sys.modules,
            "start a fresh interpreter")
    os.environ.update(FUND_DATA_DIR=str(folder / "data"), MPLCONFIGDIR=str(folder / "mpl"),
                      FUNDS_TRACE_LICENSE_SECRET="synthetic-regression-key-not-for-use")
    os.environ.pop("FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE", None)
    from fastapi.testclient import TestClient
    from app.main import app
    from app import db
    from app.services import upgrade_reread
    from . import columns

    require(Path(db.DATA_DIR).resolve() == folder / "data", "store boundary")
    require(policy in ("columns", "issuer", "routes", "combined", "observe"), "unknown private policy")
    with ExitStack() as stack:
        if policy in ("columns", "combined"):
            stack.enter_context(columns.install())
        if policy in ("issuer", "combined"):
            from . import issuer
            stack.enter_context(issuer.install())
        if policy in ("routes", "combined"):
            from . import routes
            stack.enter_context(routes.install())
        client = stack.enter_context(TestClient(app))
        require(upgrade_reread.wait_idle(120) is not False, "startup not idle")
        if policy in ("issuer", "routes", "combined"):
            from . import scopes
            scopes.initialize()
        yield client
